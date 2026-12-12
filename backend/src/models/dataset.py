from sqlalchemy import String, JSON, Double, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from src.config.database import Base
class Dataset(Base):
    __tablename__ = 'datasets'
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True)
    source: Mapped[str] = mapped_column(String(200), default='manual.json')
    records: Mapped[list] = mapped_column(JSON)
    checksum: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[float] = mapped_column(Double)
    # 接入来源：manual 为页面手工批次；intake 为交换目录自动接入。
    origin: Mapped[str] = mapped_column(String(20), default='manual')
    # 接入批次在归档与回执完成前不可分析，半成品不可用。
    intake_status: Mapped[str] = mapped_column(String(24), default='ready')
    handover_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
