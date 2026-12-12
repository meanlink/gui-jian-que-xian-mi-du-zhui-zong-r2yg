from pydantic import BaseModel, Field
class IntakeConfigInput(BaseModel):
    exchange_dir: str = Field(min_length=2, max_length=500)
    staging_dir: str = Field(min_length=2, max_length=500)
    quarantine_dir: str = Field(min_length=2, max_length=500)
    archive_dir: str = Field(min_length=2, max_length=500)
    receipt_dir: str = Field(min_length=2, max_length=500)
    scan_interval: int = Field(default=5, ge=2, le=3600)
    enabled: bool = True
