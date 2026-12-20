import re
from typing import Optional
from urllib.parse import parse_qs, urlparse

import httpx

from app.core.config import Settings
from app.schemas.analyze import AnalyzeResponse
from app.services.platforms.base import BasePlatformProvider, parse_iso8601_duration

YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_youtube_id(url: str) -> Optional[str]:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if "youtu.be" in host:
        candidate = parsed.path.strip("/").split("/")[0]
        return candidate if YOUTUBE_ID_RE.match(candidate) else None
    qs = parse_qs(parsed.query)
    if "v" in qs and YOUTUBE_ID_RE.match(qs["v"][0]):
        return qs["v"][0]
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live", "v"):
        if YOUTUBE_ID_RE.match(parts[1]):
            return parts[1]
    return None


class YouTubeProvider(BasePlatformProvider):
    platform_id = "youtube"
    platform_name = "YouTube"

    async def analyze(self, url: str, settings: Settings) -> AnalyzeResponse:
        video_id = extract_youtube_id(url)
        timeout = httpx.Timeout(min(settings.request_timeout_seconds, 10.0))

        # 1. Official YouTube Data API v3 when backend key is configured
        if settings.youtube_api_key.strip() and video_id:
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.get(
                        "https://www.googleapis.com/youtube/v3/videos",
                        params={
                            "part": "snippet,contentDetails",
                            "id": video_id,
                            "key": settings.youtube_api_key.strip(),
                        },
                    )
                if resp.status_code == 200:
                    items = resp.json().get("items") or []
                    if items:
                        snippet = items[0].get("snippet", {})
                        content = items[0].get("contentDetails", {})
                        thumbs = snippet.get("thumbnails", {})
                        thumb = (
                            thumbs.get("high", {}).get("url")
                            or thumbs.get("medium", {}).get("url")
                            or thumbs.get("default", {}).get("url")
                        )
                        duration = parse_iso8601_duration(content.get("duration", ""))
                        return self._restricted_response(
                            url=url,
                            integration_type="official_api",
                            title=snippet.get("title") or "YouTube Video",
                            author=snippet.get("channelTitle"),
                            thumbnail_url=thumb,
                            duration_seconds=duration,
                            availability_status="metadata_only",
                            message=(
                                "Official metadata loaded via YouTube Data API v3. Direct video "
                                "downloading is not authorized through this API."
                            ),
                            recovery_hint=(
                                "Download your own videos from YouTube Studio or supply a direct MP4/WebM URL."
                            ),
                        )
            except Exception:
                pass

        # 2. Official public oEmbed metadata endpoint
        if settings.enable_oembed_metadata:
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.get(
                        "https://www.youtube.com/oembed",
                        params={"url": url, "format": "json"},
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    return self._restricted_response(
                        url=url,
                        integration_type="oembed",
                        title=data.get("title") or "YouTube Video",
                        author=data.get("author_name"),
                        thumbnail_url=data.get("thumbnail_url"),
                        availability_status="metadata_only",
                        message=(
                            "YouTube metadata retrieved via official oEmbed. FLUXA does not bypass "
                            "YouTube download or DRM restrictions."
                        ),
                        recovery_hint=(
                            "Use YouTube Studio to export media you own, or paste an authorized direct MP4/WebM URL."
                        ),
                    )
            except Exception:
                pass

        return self._restricted_response(
            url=url,
            integration_type="official_api",
            title=f"YouTube Video ({video_id})" if video_id else "YouTube URL",
            availability_status="restricted",
            message=(
                "Platform recognized as YouTube, but no authorized downloadable stream is available. "
                "FLUXA respects platform restrictions and never bypasses DRM."
            ),
            recovery_hint=(
                "Configure YOUTUBE_API_KEY on the backend for official metadata, or use a direct MP4/WebM source."
            ),
        )
