from typing import Literal, Optional

from pydantic import BaseModel

PlatformId = Literal[
    "youtube",
    "instagram",
    "facebook",
    "tiktok",
    "x",
    "vimeo",
    "reddit",
    "twitch",
    "direct_mp4",
    "direct_webm",
    "unknown",
]

AvailabilityStatus = Literal[
    "available",
    "metadata_only",
    "restricted",
    "unsupported",
    "unreachable",
]

DownloadStatus = Literal[
    "queued",
    "downloading",
    "paused",
    "completed",
    "failed",
    "cancelled",
]


class ErrorDetail(BaseModel):
    code: str
    message: str
    recovery: Optional[str] = None
    request_id: Optional[str] = None


class ErrorResponse(BaseModel):
    error: ErrorDetail


class BulkActionResponse(BaseModel):
    affected_count: int
    message: str


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    database: str
    python_version: str = ""
    ffmpeg_available: bool
    ffprobe_available: bool
    ytdlp_available: bool = False
    ytdlp_version: Optional[str] = None
    ytdlp_extractors_working: int = 0
    ytdlp_extractors_total: int = 0
    storage_dir: str
    auth_required: bool
    active_downloads: int
    queued_downloads: int
