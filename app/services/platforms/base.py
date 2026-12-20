from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Dict, List, Optional

from app.core.config import Settings
from app.schemas.analyze import AnalyzeResponse, PlatformInfo, QualityOption


class BasePlatformProvider(ABC):
    platform_id: str
    platform_name: str

    @abstractmethod
    async def analyze(self, url: str, settings: Settings) -> AnalyzeResponse:
        raise NotImplementedError

    def _now(self) -> datetime:
        return datetime.now(timezone.utc)

    def _restricted_response(
        self,
        url: str,
        integration_type: str,
        title: str,
        message: str,
        recovery_hint: Optional[str] = None,
        author: Optional[str] = None,
        thumbnail_url: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        availability_status: str = "restricted",
        qualities: Optional[List[QualityOption]] = None,
    ) -> AnalyzeResponse:
        return AnalyzeResponse(
            url=url,
            normalized_url=url,
            platform=PlatformInfo(
                id=self.platform_id,  # type: ignore[arg-type]
                name=self.platform_name,
                recognized=self.platform_id != "unknown",
                integration_type=integration_type,  # type: ignore[arg-type]
            ),
            title=title,
            author=author,
            thumbnail_url=thumbnail_url,
            duration_seconds=duration_seconds,
            resolution=None,
            width=None,
            height=None,
            format=None,
            mime_type=None,
            file_size_bytes=None,
            accept_ranges=False,
            downloadable=False,
            availability_status=availability_status,  # type: ignore[arg-type]
            availability_message=message,
            recovery_hint=recovery_hint,
            preview_url=None,
            qualities=qualities or [],
            analyzed_at=self._now(),
        )


def parse_iso8601_duration(duration: str) -> Optional[float]:
    """Minimal ISO-8601 duration parser (e.g. PT1H2M30S) for YouTube Data API."""
    import re

    match = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", duration or "")
    if not match:
        return None
    days, hours, minutes, seconds = (int(v) if v else 0 for v in match.groups())
    return float(days * 86400 + hours * 3600 + minutes * 60 + seconds)


def build_token_payload(
    source_url: str,
    stream_url: str,
    platform_id: str,
    platform_name: str,
    title: str,
    quality_id: str,
    quality_label: str,
    fmt: str,
    mime_type: Optional[str],
    file_size_bytes: Optional[int],
    accept_ranges: bool,
    etag: Optional[str] = None,
    thumbnail_url: Optional[str] = None,
) -> Dict[str, object]:
    return {
        "source_url": source_url,
        "stream_url": stream_url,
        "platform_id": platform_id,
        "platform_name": platform_name,
        "title": title,
        "quality_id": quality_id,
        "quality_label": quality_label,
        "format": fmt,
        "mime_type": mime_type,
        "file_size_bytes": file_size_bytes,
        "accept_ranges": accept_ranges,
        "etag": etag,
        "thumbnail_url": thumbnail_url,
    }
