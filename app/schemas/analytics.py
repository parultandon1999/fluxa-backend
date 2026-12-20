from typing import List, Optional

from pydantic import BaseModel

from app.schemas.common import PlatformId


class PlatformStat(BaseModel):
    platform_id: PlatformId
    platform_name: str
    count: int
    bytes_downloaded: int


class DailySeriesPoint(BaseModel):
    date: str
    count: int
    completed: int
    failed: int
    bytes_downloaded: int


class AnalyticsResponse(BaseModel):
    total_downloads: int
    successful_downloads: int
    failed_downloads: int
    active_downloads: int
    queued_downloads: int
    total_bytes_downloaded: int
    average_speed_bytes_per_sec: Optional[float] = None
    platform_breakdown: List[PlatformStat]
    daily_series: List[DailySeriesPoint]
