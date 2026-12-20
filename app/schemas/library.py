from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.common import PlatformId


class MediaItemResponse(BaseModel):
    id: str
    job_id: Optional[str] = None
    title: str
    filename: str
    platform_id: PlatformId
    platform_name: str
    source_url: str
    media_kind: Literal["video", "audio"] = "video"
    format: str
    mime_type: str
    file_size_bytes: int
    duration_seconds: Optional[float] = None
    resolution: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    codec: Optional[str] = None
    thumbnail_available: bool
    subtitle_available: bool = False
    subtitle_lang: Optional[str] = None
    stream_url: str
    download_url: str
    thumbnail_url: Optional[str] = None
    subtitle_url: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class LibraryListResponse(BaseModel):
    items: List[MediaItemResponse]
    total: int
    total_size_bytes: int
    storage_limit_bytes: int


class RenameMediaRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)


class BulkDeleteLibraryRequest(BaseModel):
    ids: List[str] = Field(..., min_length=1, max_length=100)
