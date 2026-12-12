"""交换目录上的文件约定与安全工具。

文件命名：
  <交接单号>__manifest.json              交接清单
  <交接单号>__defect__<序号>.csv         缺陷数据文件
  <交接单号>__receipt.json               接入回执（本系统写出，交接方凭此清理原件）

交接单号允许字母、数字、下划线、短横线，禁止路径分隔符，杜绝目录穿越。
所有原件先复制到内部暂存区再解析，交换目录中的原件在任何阶段都不会被删除或覆盖。
"""
import csv
import hashlib
import json
import re
from pathlib import Path

HANDOVER_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_\-]{1,59}$')
MANIFEST_SUFFIX = '__manifest.json'
RECEIPT_SUFFIX = '__receipt.json'
DEFECT_RE = re.compile(r'^(?P<handover>[A-Za-z0-9][A-Za-z0-9_\-]{1,59})__defect__(?P<seq>\d+)\.csv$')
MANIFEST_RE = re.compile(r'^(?P<handover>[A-Za-z0-9][A-Za-z0-9_\-]{1,59})__manifest\.json$')


def safe_handover(handover_id: str) -> str:
    if not isinstance(handover_id, str) or not HANDOVER_RE.match(handover_id):
        raise ValueError('交接单号只能包含字母、数字、下划线或短横线（2~60位）')
    return handover_id


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def discover(root: str) -> dict[str, dict]:
    """扫描交换目录，按交接单号归并清单与缺陷文件。回执与不识别文件不参与接入。"""
    groups: dict[str, dict] = {}
    base = Path(root)
    if not base.exists() or not base.is_dir():
        return groups

    def bucket(handover_id: str) -> dict:
        return groups.setdefault(handover_id, {'manifest': None, 'defects': [], 'all': []})

    for entry in sorted(base.iterdir(), key=lambda p: p.name):
        if not entry.is_file() or entry.name.endswith(RECEIPT_SUFFIX):
            continue
        m = MANIFEST_RE.match(entry.name)
        if m:
            item = bucket(m.group('handover'))
            item['manifest'] = entry
            item['all'].append(entry)
            continue
        m = DEFECT_RE.match(entry.name)
        if m:
            item = bucket(m.group('handover'))
            item['defects'].append((int(m.group('seq')), entry))
            item['all'].append(entry)
    for item in groups.values():
        item['defects'].sort(key=lambda x: x[0])
        item['defects'] = [p for _, p in item['defects']]
    return groups


def load_manifest(path: Path) -> dict:
    with open(path, 'r', encoding='utf-8-sig') as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError('交接清单必须是 JSON 对象')
    handover_id = data.get('handover_id')
    safe_handover(handover_id)
    files = data.get('files')
    if not isinstance(files, list) or not files:
        raise ValueError('交接清单缺少 files 列表')
    expected = []
    for item in files:
        if not isinstance(item, dict):
            raise ValueError('交接清单 files 条目格式不正确')
        name = item.get('name')
        checksum = item.get('sha256')
        if not isinstance(name, str) or not name or not isinstance(checksum, str) \
                or not re.fullmatch(r'[0-9a-f]{64}', checksum):
            raise ValueError('交接清单每个文件需包含 name 与 64 位 sha256')
        expected.append({'name': name, 'sha256': checksum.lower()})
    expected_records = data.get('record_count')
    if expected_records is not None and (not isinstance(expected_records, int) or expected_records < 0):
        raise ValueError('交接清单 record_count 必须是非负整数')
    return {
        'handover_id': handover_id,
        'files': expected,
        'record_count': expected_records,
        'raw': data,
    }


def parse_defect_csv(path: Path, required_columns: list[str]) -> list[dict]:
    with open(path, 'r', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise ValueError(f'{path.name} 为空或缺少表头')
        headers = [h.strip() for h in reader.fieldnames]
        missing = [c for c in required_columns if c not in headers]
        if missing:
            raise ValueError(f'{path.name} 缺少字段：{", ".join(missing)}')
        rows = []
        for line, raw in enumerate(reader, start=2):
            if raw is None:
                continue
            row = {(k.strip() if k else k): (v.strip() if isinstance(v, str) else v) for k, v in raw.items()}
            if any(row.get(c) in (None, '') for c in required_columns):
                raise ValueError(f'{path.name} 第 {line} 行存在空字段')
            rows.append(row)
    if not rows:
        raise ValueError(f'{path.name} 没有数据行')
    return rows
