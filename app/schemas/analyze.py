from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from app.schemas.common import AvailabilityStatus, PlatformId


class AnalyzeRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)


class PlatformInfo(BaseModel):
    id: PlatformId
    name: str
    recognized: bool
    integration_type: Literal["direct_http", "official_api", "oembed", "ytdlp", "none"]


class QualityOption(BaseModel):
    id: str
    label: str
    kind: Literal["video", "audio"] = "video"
    resolution: Optional[str] = None
    height: Optional[int] = None
    bitrate_kbps: Optional[int] = None
    format: str
    mime_type: Optional[str] = None
    file_size_bytes: Optional[int] = None
    download_token: Optional[str] = None


class SubtitleOption(BaseModel):
    lang: str
    label: str
    is_auto: bool = False


class PlaylistEntry(BaseModel):
    id: str
    title: str
    url: str
    duration_seconds: Optional[float] = None
    thumbnail_url: Optional[str] = None
    uploader: Optional[str] = None


class PlaylistAnalyzeResponse(BaseModel):
    url: str
    title: str
    uploader: Optional[str] = None
    entry_count: int
    entries: List[PlaylistEntry] = Field(default_factory=list)


class AnalyzeResponse(BaseModel):
    url: str
    normalized_url: str
    platform: PlatformInfo
    title: str
    author: Optional[str] = None
    thumbnail_url: Optional[str] = None
    duration_seconds: Optional[float] = None
    resolution: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    format: Optional[str] = None
    mime_type: Optional[str] = None
    file_size_bytes: Optional[int] = None
    accept_ranges: bool = False
    downloadable: bool
    availability_status: AvailabilityStatus
    availability_message: str
    recovery_hint: Optional[str] = None
    preview_url: Optional[str] = None
    is_playlist: bool = False
    playlist_count: Optional[int] = None
    qualities: List[QualityOption] = Field(default_factory=list)
    subtitles: List[SubtitleOption] = Field(default_factory=list)
    analyzed_at: datetime
