from enum import Enum
class Role(str, Enum):
    admin = 'admin'
    analyst = 'analyst'
    viewer = 'viewer'
class JobStatus(str, Enum):
    queued = 'queued'
    running = 'running'
    completed = 'completed'
    failed = 'failed'
class IntakeStatus(str, Enum):
    # 交接单文件尚未收齐
    waiting = 'waiting'
    # 收齐后点数与指纹核准
    validating = 'validating'
    # 核准通过，数据批次入库中
    ingesting = 'ingesting'
    # 批次已入库，原件移入归档中
    archiving = 'archiving'
    # 批次与归档均就绪，回执已写
    completed = 'completed'
    # 坏件：原件隔离保留
    quarantined = 'quarantined'
    # 同号换内容等拒收情形
    rejected = 'rejected'
class IntakeFileStatus(str, Enum):
    received = 'received'
    verified = 'verified'
    quarantined = 'quarantined'
    archived = 'archived'
    rejected = 'rejected'
