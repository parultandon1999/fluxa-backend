from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict

from app.schemas.common import DownloadStatus, PlatformId


class HistoryEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    job_id: Optional[str] = None
    title: str
    filename: str
    source_url: str
    platform_id: PlatformId
    platform_name: str
    status: DownloadStatus
    file_size_bytes: int
    quality_label: str
    format: str
    error_message: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None


class HistoryListResponse(BaseModel):
    items: List[HistoryEntryResponse]
    total: int
