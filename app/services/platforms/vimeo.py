import re
from typing import List, Optional
from urllib.parse import urlparse

import httpx

from app.core.config import Settings
from app.schemas.analyze import AnalyzeResponse, PlatformInfo, QualityOption
from app.services.platforms.base import BasePlatformProvider, build_token_payload
from app.utils.url_tokens import sign_download_token

VIMEO_ID_RE = re.compile(r"/(\d+)")


def extract_vimeo_id(url: str) -> Optional[str]:
    parsed = urlparse(url)
    match = VIMEO_ID_RE.search(parsed.path or "")
    return match.group(1) if match else None


class VimeoProvider(BasePlatformProvider):
    platform_id = "vimeo"
    platform_name = "Vimeo"

    async def analyze(self, url: str, settings: Settings) -> AnalyzeResponse:
        video_id = extract_vimeo_id(url)
        timeout = httpx.Timeout(min(settings.request_timeout_seconds, 10.0))

        # 1. Official Vimeo API when owner access token is configured
        token_env = settings.vimeo_access_token.strip()
        if token_env and video_id:
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.get(
                        f"https://api.vimeo.com/videos/{video_id}",
                        headers={
                            "Authorization": f"Bearer {token_env}",
                            "Accept": "application/vnd.vimeo.*+json;version=3.4",
                        },
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    title = data.get("name") or f"Vimeo Video {video_id}"
                    author = (data.get("user") or {}).get("name")
                    duration = float(data["duration"]) if isinstance(data.get("duration"), (int, float)) else None
                    pictures = (data.get("pictures") or {}).get("sizes") or []
                    thumb = pictures[-1].get("link") if pictures else None

                    qualities: List[QualityOption] = []
                    for entry in data.get("download") or []:
                        link = entry.get("link")
                        if not link or not str(link).startswith("https://"):
                            continue
                        height = entry.get("height")
                        width = entry.get("width")
                        res_label = f"{width}x{height}" if width and height else None
                        q_label = entry.get("rendition") or (f"{height}p" if height else "Original")
                        q_id = q_label.lower().replace(" ", "_")
                        size = entry.get("size") if isinstance(entry.get("size"), int) else None
                        mime = entry.get("type") or "video/mp4"
                        fmt = "webm" if "webm" in str(mime).lower() else "mp4"
                        signed = sign_download_token(
                            build_token_payload(
                                source_url=url,
                                stream_url=link,
                                platform_id="vimeo",
                                platform_name="Vimeo",
                                title=title,
                                quality_id=q_id,
                                quality_label=q_label,
                                fmt=fmt,
                                mime_type=mime,
                                file_size_bytes=size,
                                accept_ranges=True,
                                thumbnail_url=thumb,
                            ),
                            secret=settings.token_secret,
                        )
                        qualities.append(
                            QualityOption(
                                id=q_id,
                                label=q_label,
                                resolution=res_label,
                                height=height if isinstance(height, int) else None,
                                format=fmt,
                                mime_type=mime,
                                file_size_bytes=size,
                                download_token=signed,
                            )
                        )

                    if qualities:
                        top = qualities[0]
                        return AnalyzeResponse(
                            url=url,
                            normalized_url=url,
                            platform=PlatformInfo(
                                id="vimeo",
                                name="Vimeo",
                                recognized=True,
                                integration_type="official_api",
                            ),
                            title=title,
                            author=author,
                            thumbnail_url=thumb,
                            duration_seconds=duration,
                            resolution=top.resolution,
                            height=top.height,
                            format=top.format,
                            mime_type=top.mime_type,
                            file_size_bytes=top.file_size_bytes,
                            accept_ranges=True,
                            downloadable=True,
                            availability_status="available",
                            availability_message="Authorized progressive download links returned by the official Vimeo API.",
                            qualities=qualities,
                            analyzed_at=self._now(),
                        )

                    return self._restricted_response(
                        url=url,
                        integration_type="official_api",
                        title=title,
                        author=author,
                        thumbnail_url=thumb,
                        duration_seconds=duration,
                        availability_status="metadata_only",
                        message="Metadata fetched via Vimeo API, but this account does not have download links enabled for the video.",
                        recovery_hint="Enable downloads in Vimeo video settings or provide a direct MP4/WebM link.",
                    )
            except Exception:
                pass

        # 2. Official public oEmbed metadata fallback
        if settings.enable_oembed_metadata:
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.get(
                        "https://vimeo.com/api/oembed.json",
                        params={"url": url},
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    duration = float(data["duration"]) if isinstance(data.get("duration"), (int, float)) else None
                    return self._restricted_response(
                        url=url,
                        integration_type="oembed",
                        title=data.get("title") or "Vimeo Video",
                        author=data.get("author_name"),
                        thumbnail_url=data.get("thumbnail_url"),
                        duration_seconds=duration,
                        availability_status="metadata_only",
                        message=(
                            "Vimeo metadata retrieved via official oEmbed. Downloading requires an authorized "
                            "VIMEO_ACCESS_TOKEN on the backend for videos you have rights to save."
                        ),
                        recovery_hint="Set VIMEO_ACCESS_TOKEN in backend .env for authorized downloads.",
                    )
            except Exception:
                pass

        return self._restricted_response(
            url=url,
            integration_type="official_api",
            title=f"Vimeo Video ({video_id})" if video_id else "Vimeo URL",
            availability_status="restricted",
            message="Platform recognized as Vimeo. Direct downloads require an authorized Vimeo API access token.",
            recovery_hint="Configure VIMEO_ACCESS_TOKEN on the backend or paste a direct MP4/WebM URL.",
        )
