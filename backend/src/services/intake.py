"""接入任务的查询与配置服务（页面/API 使用）。"""
from pathlib import Path
from fastapi import HTTPException
from sqlalchemy import select, func
from src.models import Dataset, IntakeBatch, IntakeConfig, IntakeFile
from src.services.intake_runner import ensure_config, scan_once

_VIEW_GROUPS = {
    'waiting': ('waiting',),
    'quarantined': ('quarantined',),
    'archiving': ('validating', 'ingesting', 'archiving'),
    'completed': ('completed',),
    'rejected': ('rejected',),
}


def get_config(db) -> IntakeConfig:
    return ensure_config(db)


def update_config(db, data) -> IntakeConfig:
    cfg = ensure_config(db)
    fields = ('exchange_dir', 'staging_dir', 'quarantine_dir', 'archive_dir',
              'receipt_dir', 'scan_interval', 'enabled')
    for field in fields:
        setattr(cfg, field, getattr(data, field))
    import time
    cfg.updated_at = time.time()
    db.flush()
    for d in (cfg.exchange_dir, cfg.staging_dir, cfg.quarantine_dir,
              cfg.archive_dir, cfg.receipt_dir):
        Path(d).mkdir(parents=True, exist_ok=True)
    return cfg


def list_batches(db, view: str | None = None):
    stmt = select(IntakeBatch).order_by(IntakeBatch.id.desc())
    if view and view in _VIEW_GROUPS:
        stmt = stmt.where(IntakeBatch.status.in_(_VIEW_GROUPS[view]))
    return list(db.scalars(stmt))


def counts_by_view(db) -> dict:
    rows = db.execute(select(IntakeBatch.status, func.count())
                      .group_by(IntakeBatch.status)).all()
    raw = {status: n for status, n in rows}
    return {
        'waiting': raw.get('waiting', 0),
        'quarantined': raw.get('quarantined', 0),
        'archiving': sum(raw.get(s, 0) for s in ('validating', 'ingesting', 'archiving')),
        'completed': raw.get('completed', 0),
        'rejected': raw.get('rejected', 0),
    }


def batch_detail(db, batch_id: int) -> dict:
    batch = db.get(IntakeBatch, batch_id)
    if not batch:
        raise HTTPException(404, '接入批次不存在')
    files = list(db.scalars(select(IntakeFile)
                            .where(IntakeFile.batch_id == batch_id)
                            .order_by(IntakeFile.id)))
    dataset = db.get(Dataset, batch.dataset_id) if batch.dataset_id else None
    return {
        'batch': batch,
        'files': files,
        'dataset': dataset,
    }


def retry_quarantine(db, batch_id: int) -> IntakeBatch:
    """隔离件经交接方替换/补齐后，重置为待齐重新扫描；不新增批次记录。"""
    from sqlalchemy import delete
    from src.models import IntakeFile
    import time
    batch = db.get(IntakeBatch, batch_id)
    if not batch:
        raise HTTPException(404, '接入批次不存在')
    if batch.status != 'quarantined':
        raise HTTPException(409, '仅隔离中的交接单可以重新等待接收')
    # 清空隔离阶段的指纹与文件登记，允许交接方以同号替换内容后重新核准；历史原因留痕审计。
    db.execute(delete(IntakeFile).where(IntakeFile.batch_id == batch.id))
    batch.status = 'waiting'
    batch.reason = ''
    batch.manifest_checksum = ''
    batch.expected_files = 0
    batch.expected_records = 0
    batch.received_files = 0
    batch.updated_at = time.time()
    db.flush()
    return batch


def trigger_scan() -> dict:
    return scan_once()
