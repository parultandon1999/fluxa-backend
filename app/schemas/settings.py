from typing import Literal, Optional

from pydantic import BaseModel, Field

QualityPreset = Literal["original", "1080p", "720p", "480p", "360p"]
FilenameFormat = Literal["{title}", "{platform}_{title}", "{date}_{title}", "{title}_{quality}"]


class SettingsResponse(BaseModel):
    max_concurrent_downloads: int
    default_quality: QualityPreset
    auto_retry: bool
    max_retries: int
    filename_format: FilenameFormat
    clipboard_suggestions: bool
    max_file_size_mb: int
    storage_limit_mb: int
    storage_used_bytes: int
    library_count: int
    history_count: int


class UpdateSettingsRequest(BaseModel):
    max_concurrent_downloads: Optional[int] = Field(default=None, ge=1, le=8)
    default_quality: Optional[QualityPreset] = None
    auto_retry: Optional[bool] = None
    max_retries: Optional[int] = Field(default=None, ge=0, le=5)
    filename_format: Optional[FilenameFormat] = None
    clipboard_suggestions: Optional[bool] = None
