"""交换目录自动接入状态机。

阶段推进（每一步都先落库再做副作用，崩溃后按原次接续）：
  waiting     清单/缺陷未收齐，或新文件仍在交换目录落盘 —— 只等待，不建批
  validating  收齐后复制到暂存，点数与 SHA256 指纹核准
  ingesting   核准通过则创建（且只创建一次）不可变 Dataset，半成品标记不可分析
  archiving   原件移入归档目录，保留原始文件名与交接单号层级
  completed   批次与归档均就绪后，原子写出回执；交接方凭回执清理原件

异常出口：
  quarantined 坏件隔离，原件复制保留，交换目录原件不动
  rejected    同号换内容（指纹与首次登记不一致）等，拒绝接入并保留原件

并发：Redis 扫描锁保证同一时刻只有一个接入进程扫描；数据库行锁
(with_for_update/skip_locked) 保证多进程同时推进时同一交接单只被处理一次。
"""
import json
import os
import shutil
import time
from pathlib import Path

import redis
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.config.database import Session
from src.config.settings import REDIS_URL, INTAKE_BASE_DIR
from src.constants.enums import IntakeFileStatus
from src.models import Dataset, IntakeBatch, IntakeConfig, IntakeFile
from src.services import intake_exchange as exchange
from src.services.audit import record
from src.services.business import metadata
from src.utils.serialization import checksum

SCAN_LOCK_KEY = 'intake:scan-lock'
SCAN_LOCK_TTL = 55
ACTIVE_STATUSES = ('waiting', 'validating', 'ingesting', 'archiving')


def _now() -> float:
    return time.time()


def ensure_config(db) -> IntakeConfig:
    cfg = db.get(IntakeConfig, 1)
    if cfg is None:
        base = INTAKE_BASE_DIR
        cfg = IntakeConfig(
            id=1,
            exchange_dir=os.path.join(base, 'exchange'),
            staging_dir=os.path.join(base, 'staging'),
            quarantine_dir=os.path.join(base, 'quarantine'),
            archive_dir=os.path.join(base, 'archive'),
            receipt_dir=os.path.join(base, 'receipts'),
            scan_interval=5,
            enabled=True,
            updated_at=_now(),
        )
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg


def _touch(batch: IntakeBatch, db):
    batch.updated_at = _now()
    db.flush()


def _staging_root(cfg: IntakeConfig, handover_id: str) -> Path:
    return Path(cfg.staging_dir) / handover_id


def _archive_root(cfg: IntakeConfig, handover_id: str) -> Path:
    return Path(cfg.archive_dir) / handover_id


def _quarantine_root(cfg: IntakeConfig, handover_id: str) -> Path:
    return Path(cfg.quarantine_dir) / handover_id


def _receipt_path(cfg: IntakeConfig, handover_id: str) -> Path:
    return Path(cfg.receipt_dir) / f'{handover_id}__receipt.json'


def _copy_preserved(src: Path, dst_dir: Path) -> Path:
    """复制保留原件：目标目录独立、文件名不覆盖（重名追加序号）。"""
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / src.name
    seq = 1
    while dst.exists():
        dst = dst_dir / f'{src.stem}.dup{seq}{src.suffix}'
        seq += 1
    shutil.copy2(src, dst)
    return dst


def _register_file(batch: IntakeBatch, role: str, src: Path, digest: str,
                   status: str, stored_path: str = '', detail: str = '') -> IntakeFile:
    return IntakeFile(
        batch_id=batch.id, role=role, original_name=src.name, checksum=digest,
        size_bytes=src.stat().st_size, status=status, stored_path=stored_path,
        detail=detail, updated_at=_now(),
    )


def _quarantine(db, cfg, batch: IntakeBatch, reason: str, bad_files: list[Path]):
    """坏件隔离：原件复制到隔离区保留，交换目录原件保持不动。"""
    qroot = _quarantine_root(cfg, batch.handover_id)
    for src in bad_files:
        try:
            digest = exchange.sha256_file(src)
            dst = _copy_preserved(src, qroot)
            db.add(_register_file(batch, 'defect', src, digest,
                                  IntakeFileStatus.quarantined.value, str(dst), reason))
        except Exception as exc:  # 隔离本身失败也要留下痕迹，原件仍在交换目录
            db.add(_register_file(batch, 'defect', src, '',
                                  IntakeFileStatus.quarantined.value, '', f'隔离失败：{exc}'))
    batch.status = 'quarantined'
    batch.reason = reason[:1000]
    _touch(batch, db)
    record(db, 'intake', 'intake.quarantined',
           {'handover_id': batch.handover_id, 'reason': reason})


def _reject(db, batch: IntakeBatch, reason: str, file_name: str = ''):
    batch.status = 'rejected'
    batch.reason = reason[:1000]
    _touch(batch, db)
    record(db, 'intake', 'intake.rejected',
           {'handover_id': batch.handover_id, 'file': file_name, 'reason': reason})


def _coerce_records(rows: list[dict]) -> list[dict]:
    """按业务元数据把 CSV 文本行转成与手工接入一致的数值记录。"""
    import math
    columns = {c['key']: c for c in metadata()['columns']}
    out = []
    for index, row in enumerate(rows, start=1):
        clean = {}
        for key, col in columns.items():
            value = row.get(key)
            if value is None or value == '':
                raise ValueError(f'第 {index} 行缺少字段 {col["label"]}')
            if col['type'] == 'number':
                try:
                    if isinstance(value, bool) or not math.isfinite(float(value)):
                        raise ValueError
                    clean[key] = float(value)
                except (TypeError, ValueError, OverflowError):
                    raise ValueError(f'第 {index} 行 {col["label"]} 必须为有限数值')
            else:
                clean[key] = str(value)
        out.append(clean)
    return out


def _validate_rows(records: list[dict]):
    """复用业务分析口径做数据有效性检查（里程、等级等），坏件不入库。"""
    import math
    severity_ok = {1.0, 2.0, 3.0, 4.0, 5.0}
    for index, row in enumerate(records, start=1):
        mileage = row.get('mileage_km')
        lateral = row.get('lateral_mm')
        severity = row.get('severity')
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                   for v in (mileage, lateral, severity)):
            raise ValueError(f'第 {index} 行数值字段无效')
        if mileage < 0:
            raise ValueError(f'第 {index} 行里程为负')
        if float(severity) not in severity_ok or float(severity) != int(severity):
            raise ValueError(f'第 {index} 行复核等级须为 1~5 整数')
        if not str(row.get('defect_id', '')).strip():
            raise ValueError(f'第 {index} 行缺陷编号为空')


def _process_handover(db, cfg: IntakeConfig, handover_id: str, group: dict):
    """处理单个交接单号；调用方已持有扫描锁。行锁保证同号只接收一次。"""
    batch = db.scalar(select(IntakeBatch).where(IntakeBatch.handover_id == handover_id)
                      .with_for_update(skip_locked=True))
    if batch is None:
        # 并发下另一个进程可能刚插入，唯一约束兜底；插入失败者本轮跳过。
        try:
            batch = IntakeBatch(handover_id=handover_id, status='waiting',
                                created_at=_now(), updated_at=_now())
            db.add(batch)
            db.flush()
        except IntegrityError:
            db.rollback()
            return
    else:
        if batch.status in ('completed', 'quarantined', 'rejected'):
            # 已结案的交接单：同号换内容必须拒绝；完全一致则幂等忽略。
            _post_close_check(db, cfg, batch, group)
            return

    batch.attempts += 1
    manifest_path = group.get('manifest')
    defects = group.get('defects', [])

    # 1) 待齐：清单与至少一个缺陷文件到齐才继续，先后到达均等待。
    if manifest_path is None or not defects:
        batch.status = 'waiting'
        batch.received_files = len(defects) + (1 if manifest_path else 0)
        _touch(batch, db)
        return

    # 2) 清单解析（坏件）。
    try:
        manifest = exchange.load_manifest(manifest_path)
    except Exception as exc:
        _quarantine(db, cfg, batch, f'交接清单无法解析：{exc}', [manifest_path])
        return

    expected_names = [item['name'] for item in manifest['files']]
    expected_map = {item['name']: item['sha256'] for item in manifest['files']}
    present = {p.name: p for p in group['all']}

    # 清单列出的文件必须全部到达；多出的未登记文件不影响收齐判断，但需在核准时核对。
    missing = [name for name in expected_names if name not in present]
    if missing:
        batch.status = 'waiting'
        batch.expected_files = len(expected_names)
        batch.received_files = len(group['all'])
        batch.manifest_checksum = exchange.sha256_file(manifest_path)
        _touch(batch, db)
        return

    # 同号换内容：首次收齐后只认第一次的清单指纹。
    # 隔离重试（quarantined -> waiting，指纹已在 retry 动作中清空）属于合法替换，不受此限。
    manifest_digest = exchange.sha256_file(manifest_path)
    if batch.manifest_checksum and batch.manifest_checksum != manifest_digest:
        _reject(db, batch, '同一交接单号的清单内容发生变化，拒绝接收', manifest_path.name)
        return
    batch.manifest_checksum = manifest_digest
    batch.expected_files = len(expected_names)
    batch.expected_records = manifest['record_count'] or 0
    batch.received_files = len(group['all'])
    batch.status = 'validating'
    _touch(batch, db)

    # 3) 点数与指纹核准。先复制原件到暂存区，再对暂存副本算指纹，避免扫描期间文件被改写。
    sroot = _staging_root(cfg, handover_id)
    staged: dict[str, Path] = {}
    try:
        for name in expected_names:
            src = present[name]
            dst = _copy_preserved(src, sroot)
            staged[name] = dst
    except OSError as exc:
        _quarantine(db, cfg, batch, f'原件复制到暂存区失败：{exc}', list(present.values()))
        return

    bad = []
    reasons = []
    for name in expected_names:
        actual = exchange.sha256_file(staged[name])
        if actual != expected_map[name]:
            bad.append(present[name])
            reasons.append(f'{name} 指纹与清单不符')
    if bad:
        _quarantine(db, cfg, batch, '；'.join(reasons), bad)
        return

    # 清单里的缺陷文件必须与磁盘上的同号缺陷文件一一对应，点数核准。
    defect_names = [p.name for p in defects]
    listed_defects = [n for n in expected_names if exchange.DEFECT_RE.match(n)]
    if sorted(listed_defects) != sorted(defect_names):
        _quarantine(db, cfg, batch,
                    f'点数不符：清单 {len(listed_defects)} 个缺陷文件，目录实到 {len(defect_names)} 个',
                    defects)
        return

    # 4) 解析缺陷 CSV 并做业务字段校验。
    required = [c['key'] for c in metadata()['columns']]
    all_records = []
    for name in listed_defects:
        try:
            rows = exchange.parse_defect_csv(staged[name], required)
            all_records.extend(_coerce_records(rows))
        except Exception as exc:
            _quarantine(db, cfg, batch, f'缺陷文件 {name} 校验失败：{exc}', [present[name]])
            return
    try:
        _validate_rows(all_records)
    except ValueError as exc:
        _quarantine(db, cfg, batch, str(exc), defects)
        return
    if manifest['record_count'] is not None and manifest['record_count'] != len(all_records):
        _quarantine(db, cfg, batch,
                    f'记录点数不符：清单声明 {manifest["record_count"]} 条，实际 {len(all_records)} 条',
                    defects)
        return

    # 指纹核准通过，登记文件指纹（幂等：重复推进不重复登记）。
    existing = {f.original_name: f for f in db.scalars(
        select(IntakeFile).where(IntakeFile.batch_id == batch.id))}
    for name in listed_defects:
        if name not in existing:
            db.add(_register_file(batch, 'defect', present[name],
                                  expected_map[name], IntakeFileStatus.verified.value,
                                  str(staged[name])))
    if manifest_path.name not in existing:
        manifest_staged = staged.get(manifest_path.name)
        if manifest_staged is None:
            manifest_staged = _copy_preserved(manifest_path, sroot)
        db.add(_register_file(batch, 'manifest', manifest_path, manifest_digest,
                              IntakeFileStatus.verified.value, str(manifest_staged)))

    # 5) 入库：只建一次 Dataset。重试时复用同一批次，不新增批次、不丢原件。
    batch.status = 'ingesting'
    _touch(batch, db)
    if batch.dataset_id is None:
        name = f'自动接入 · 交接单 {handover_id}'
        if db.scalar(select(Dataset).where(Dataset.name == name)):
            name = f'{name} · 批次 {batch.id}'
        dataset = Dataset(
            name=name, source=manifest_path.name, records=all_records,
            checksum=checksum(all_records), created_at=_now(),
            origin='intake', intake_status='preparing', handover_id=handover_id,
        )
        db.add(dataset)
        db.flush()
        batch.dataset_id = dataset.id
        record(db, 'intake', 'intake.dataset_created',
               {'handover_id': handover_id, 'dataset_id': dataset.id, 'rows': len(all_records)})
    _touch(batch, db)

    # 6) 归档：暂存原件移入归档区（移动而非复制，归档区保留原件且暂存可安全清理）。
    batch.status = 'archiving'
    _touch(batch, db)
    aroot = _archive_root(cfg, handover_id)
    aroot.mkdir(parents=True, exist_ok=True)
    for f in db.scalars(select(IntakeFile).where(IntakeFile.batch_id == batch.id)):
        target = aroot / f.original_name
        if not target.exists():
            src = Path(f.stored_path) if f.stored_path else sroot / f.original_name
            if src.exists():
                shutil.move(str(src), str(target))
        f.stored_path = str(target)
        f.status = IntakeFileStatus.archived.value
        f.updated_at = _now()
    # 暂存目录若已空则清理；残留（隔离副本等）不影响归档完成判定。
    try:
        if sroot.exists() and not any(sroot.iterdir()):
            sroot.rmdir()
    except OSError:
        pass

    # 7) 批次与归档均就绪后才写回执；原子替换保证不会出现半截回执。
    dataset = db.get(Dataset, batch.dataset_id)
    dataset.intake_status = 'ready'
    receipt = {
        'handover_id': handover_id,
        'dataset_id': dataset.id,
        'dataset_checksum': dataset.checksum,
        'record_count': len(dataset.records),
        'files': [{'name': f.original_name, 'sha256': f.checksum}
                  for f in db.scalars(select(IntakeFile)
                                      .where(IntakeFile.batch_id == batch.id)
                                      .order_by(IntakeFile.id))],
        'archived_at': _now(),
        'notice': '接入完成且原件已归档，交接方可凭本回执清理交换目录中的对应原件。',
    }
    receipt_path = _receipt_path(cfg, handover_id)
    _atomic_write_json(receipt_path, receipt)
    batch.receipt_path = str(receipt_path)
    batch.status = 'completed'
    batch.completed_at = _now()
    batch.reason = ''
    _touch(batch, db)
    record(db, 'intake', 'intake.completed',
           {'handover_id': handover_id, 'dataset_id': dataset.id, 'receipt': str(receipt_path)})


def _atomic_write_json(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.tmp-{os.getpid()}')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _post_close_check(db, cfg: IntakeConfig, batch: IntakeBatch, group: dict):
    """已结案交接单的后续到达：内容一致则忽略；同号换内容拒绝并保留原件。"""
    if not group.get('manifest'):
        return
    try:
        digest = exchange.sha256_file(group['manifest'])
    except OSError:
        return
    if digest != batch.manifest_checksum:
        _reject(db, batch,
                f'交接单 {batch.handover_id} 已结案（{batch.status}），新到清单内容与首次接收不一致，拒绝接收',
                group['manifest'].name)
        return
    # 内容完全一致的重复投递：幂等忽略，确保只接收一次。
    for src in group['all']:
        try:
            actual = exchange.sha256_file(src)
        except OSError:
            continue
        known = next((f for f in db.scalars(select(IntakeFile)
                                            .where(IntakeFile.batch_id == batch.id))
                      if f.original_name == src.name), None)
        if known and known.checksum and known.checksum != actual:
            _reject(db, batch,
                    f'交接单 {batch.handover_id} 已结案，文件 {src.name} 内容被替换，拒绝接收',
                    src.name)
            return


def _resume_interrupted(db, cfg: IntakeConfig):
    """启动/每轮先恢复中断在半成品阶段的交接单，按原状态继续，不新增批次。

    行锁在 Postgres 上保证多进程不会同时接续同一交接单；提交由 scan_once 统一处理，
    单条恢复失败仅回滚该条，不影响其他交接单。
    """
    rows = db.scalars(select(IntakeBatch).where(IntakeBatch.status.in_(ACTIVE_STATUSES))
                      .with_for_update(skip_locked=True)).all()
    for batch in rows:
        group = exchange.discover(cfg.exchange_dir).get(batch.handover_id)
        if group is None:
            # 交换目录原件已被交接方提前清理：归档/回执未完成时仍可凭暂存与登记继续。
            group = {'manifest': None, 'defects': [], 'all': []}
        try:
            _resume_one(db, cfg, batch, group)
            db.commit()
        except Exception:
            db.rollback()
            import logging
            logging.exception('intake resume failed: %s', batch.handover_id)


def _resume_one(db, cfg: IntakeConfig, batch: IntakeBatch, group: dict):
    """按中断阶段接续：ingesting/archiving 不依赖清单重新核准，直接续跑后续步骤。"""
    if batch.status == 'waiting' or batch.status == 'validating':
        if group.get('manifest') and group.get('defects'):
            _process_handover(db, cfg, batch.handover_id, group)
        return

    if batch.dataset_id is None:
        # 入库前中断，回到校验阶段重走（指纹已登记，不会重复建批）。
        if group.get('manifest') and group.get('defects'):
            batch.status = 'validating'
            db.flush()
            _process_handover(db, cfg, batch.handover_id, group)
        return

    # 归档阶段中断：凭 IntakeFile 登记与暂存/归档目录续跑。
    batch.status = 'archiving'
    _touch(batch, db)
    sroot = _staging_root(cfg, batch.handover_id)
    aroot = _archive_root(cfg, batch.handover_id)
    aroot.mkdir(parents=True, exist_ok=True)
    for f in db.scalars(select(IntakeFile).where(IntakeFile.batch_id == batch.id)):
        target = aroot / f.original_name
        if not target.exists():
            src = Path(f.stored_path) if f.stored_path and Path(f.stored_path).exists() \
                else sroot / f.original_name
            if src.exists() and src.resolve() != target.resolve():
                shutil.move(str(src), str(target))
        f.stored_path = str(target)
        f.status = IntakeFileStatus.archived.value
        f.updated_at = _now()

    dataset = db.get(Dataset, batch.dataset_id)
    dataset.intake_status = 'ready'
    receipt_path = _receipt_path(cfg, batch.handover_id)
    if not receipt_path.exists():
        receipt = {
            'handover_id': batch.handover_id,
            'dataset_id': dataset.id,
            'dataset_checksum': dataset.checksum,
            'record_count': len(dataset.records),
            'files': [{'name': f.original_name, 'sha256': f.checksum}
                      for f in db.scalars(select(IntakeFile)
                                          .where(IntakeFile.batch_id == batch.id)
                                          .order_by(IntakeFile.id))],
            'archived_at': _now(),
            'notice': '接入完成且原件已归档，交接方可凭本回执清理交换目录中的对应原件。',
        }
        _atomic_write_json(receipt_path, receipt)
    batch.receipt_path = str(receipt_path)
    batch.status = 'completed'
    batch.completed_at = _now()
    _touch(batch, db)
    record(db, 'intake', 'intake.resumed',
           {'handover_id': batch.handover_id, 'dataset_id': dataset.id})


def scan_once() -> dict:
    """执行一轮扫描，返回本轮处理摘要。供 worker 周期调用与页面手动触发。"""
    r = redis.Redis.from_url(REDIS_URL, socket_timeout=3)
    lock = r.set(SCAN_LOCK_KEY, f'{os.getpid()}-{_now()}', nx=True, ex=SCAN_LOCK_TTL)
    if not lock:
        r.close()
        return {'skipped': '另一个接入进程正在扫描'}
    try:
        with Session() as db:
            cfg = ensure_config(db)
            if not cfg.enabled:
                return {'skipped': '接入已停用'}
            for d in (cfg.exchange_dir, cfg.staging_dir, cfg.quarantine_dir,
                      cfg.archive_dir, cfg.receipt_dir):
                Path(d).mkdir(parents=True, exist_ok=True)
            _resume_interrupted(db, cfg)
            groups = exchange.discover(cfg.exchange_dir)
            touched = 0
            for handover_id, group in groups.items():
                try:
                    _process_handover(db, cfg, handover_id, group)
                    db.commit()
                    touched += 1
                except Exception:
                    db.rollback()
                    # 单交接单失败不影响其他交接单，下一轮扫描自动重试同一批次。
                    import logging
                    logging.exception('intake handover failed: %s', handover_id)
            return {'scanned': len(groups), 'touched': touched}
    finally:
        try:
            r.delete(SCAN_LOCK_KEY)
        except Exception:
            pass
        r.close()
