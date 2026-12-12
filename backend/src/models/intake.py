from sqlalchemy import String, Double, Integer, Boolean, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column
from src.config.database import Base


class IntakeConfig(Base):
    """交换目录接入配置：单行（id=1），页面可改目录与启停。"""
    __tablename__ = 'intake_configs'
    id: Mapped[int] = mapped_column(primary_key=True)
    exchange_dir: Mapped[str] = mapped_column(String(500))
    staging_dir: Mapped[str] = mapped_column(String(500))
    quarantine_dir: Mapped[str] = mapped_column(String(500))
    archive_dir: Mapped[str] = mapped_column(String(500))
    receipt_dir: Mapped[str] = mapped_column(String(500))
    scan_interval: Mapped[int] = mapped_column(Integer, default=5)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[float] = mapped_column(Double)


class IntakeBatch(Base):
    """以交接单号聚合的接入批次，状态机各阶段持久化，崩溃后按原次接续。"""
    __tablename__ = 'intake_batches'
    id: Mapped[int] = mapped_column(primary_key=True)
    handover_id: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default='waiting', index=True)
    expected_files: Mapped[int] = mapped_column(Integer, default=0)
    expected_records: Mapped[int] = mapped_column(Integer, default=0)
    received_files: Mapped[int] = mapped_column(Integer, default=0)
    manifest_checksum: Mapped[str] = mapped_column(String(64), default='')
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey('datasets.id'), nullable=True)
    receipt_path: Mapped[str] = mapped_column(String(500), default='')
    reason: Mapped[str] = mapped_column(String(1000), default='')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[float] = mapped_column(Double)
    updated_at: Mapped[float] = mapped_column(Double)
    completed_at: Mapped[float | None] = mapped_column(Double, nullable=True)


class IntakeFile(Base):
    """交接单下每个物理文件的接收记录与指纹，用于点数、核准与拒收判定。"""
    __tablename__ = 'intake_files'
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey('intake_batches.id'), index=True)
    role: Mapped[str] = mapped_column(String(20), default='defect')
    original_name: Mapped[str] = mapped_column(String(255))
    checksum: Mapped[str] = mapped_column(String(64), default='')
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default='received')
    stored_path: Mapped[str] = mapped_column(String(500), default='')
    detail: Mapped[str] = mapped_column(Text, default='')
    updated_at: Mapped[float] = mapped_column(Double)
