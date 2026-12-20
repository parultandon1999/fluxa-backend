from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import DownloadStatus, PlatformId


class CreateDownloadRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    quality_id: str = Field(default="original", max_length=64)
    download_token: Optional[str] = Field(default=None, max_length=4096)
    custom_filename: Optional[str] = Field(default=None, max_length=140)
    subtitle_lang: Optional[str] = Field(default=None, max_length=24)
    priority: int = Field(default=0, ge=0, le=100)


class BatchDownloadRequest(BaseModel):
    urls: List[str] = Field(..., min_length=1, max_length=50)
    quality_id: str = Field(default="original", max_length=64)
    priority: int = Field(default=0, ge=0, le=100)


class BatchDownloadFailure(BaseModel):
    url: str
    error: str


class BatchDownloadResponse(BaseModel):
    created: List["DownloadJobResponse"]
    failed: List[BatchDownloadFailure]


class UpdatePriorityRequest(BaseModel):
    priority: int = Field(..., ge=0, le=100)


class DownloadJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    source_url: str
    platform_id: PlatformId
    platform_name: str
    title: str
    filename: str
    thumbnail_url: Optional[str] = None
    quality_label: str
    media_kind: Literal["video", "audio"] = "video"
    subtitle_lang: Optional[str] = None
    format: str
    mime_type: Optional[str] = None
    status: DownloadStatus
    progress_percent: float
    bytes_downloaded: int
    total_bytes: Optional[int] = None
    speed_bytes_per_sec: float
    eta_seconds: Optional[float] = None
    accept_ranges: bool
    priority: int
    retry_count: int
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    recovery_hint: Optional[str] = None
    library_item_id: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    updated_at: datetime


class DownloadCounts(BaseModel):
    all: int
    active: int
    queued: int
    completed: int
    failed: int


class DownloadListResponse(BaseModel):
    items: List[DownloadJobResponse]
    total: int
    counts: DownloadCounts
