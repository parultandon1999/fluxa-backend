from datetime import datetime, timezone
from typing import Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx

from app.core.config import Settings
from app.core.errors import FluxaError
from app.core.security import validate_remote_url
from app.schemas.analyze import AnalyzeResponse, PlatformInfo, QualityOption
from app.services.platforms.base import BasePlatformProvider, build_token_payload
from app.utils.formatting import title_from_url_path
from app.utils.url_tokens import sign_download_token

SUPPORTED_MIME_TO_FORMAT: Dict[str, str] = {
    "video/mp4": "mp4",
    "video/x-m4v": "mp4",
    "video/webm": "webm",
    "application/mp4": "mp4",
}

REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def _parse_content_range_total(header_val: Optional[str]) -> Optional[int]:
    if not header_val or "/" not in header_val:
        return None
    total_part = header_val.rsplit("/", 1)[-1].strip()
    if total_part.isdigit():
        return int(total_part)
    return None


def _clean_mime(content_type: Optional[str]) -> str:
    if not content_type:
        return ""
    return content_type.split(";", 1)[0].strip().lower()


async def probe_direct_headers(
    url: str,
    settings: Settings,
) -> Tuple[str, Dict[str, str], Optional[int]]:
    """Follow redirects manually with SSRF validation on every hop and inspect headers."""
    current_url = url
    timeout = httpx.Timeout(settings.request_timeout_seconds)
    headers = {"User-Agent": "FLUXA/1.0 (+media-analyzer)"}

    async with httpx.AsyncClient(follow_redirects=False, timeout=timeout, verify=True) as client:
        for _ in range(settings.max_redirect_hops + 1):
            await validate_remote_url(current_url, settings)
            try:
                resp = await client.head(current_url, headers=headers)
            except httpx.HTTPError as exc:
                raise FluxaError(
                    code="UPSTREAM_UNREACHABLE",
                    message="Could not connect to the remote media server.",
                    status_code=502,
                    recovery="Verify the URL is online and try again.",
                ) from exc

            if resp.status_code in REDIRECT_STATUSES:
                location = resp.headers.get("location")
                if not location:
                    break
                current_url = urljoin(current_url, location)
                continue

            if resp.status_code in (403, 405, 501):
                # Some origins forbid HEAD; fall back to a 1-byte Range GET probe
                try:
                    async with client.stream(
                        "GET",
                        current_url,
                        headers={**headers, "Range": "bytes=0-0"},
                    ) as get_resp:
                        if get_resp.status_code in REDIRECT_STATUSES:
                            location = get_resp.headers.get("location")
                            if not location:
                                break
                            current_url = urljoin(current_url, location)
                            continue
                        resp_headers = {k.lower(): v for k, v in get_resp.headers.items()}
                        total = _parse_content_range_total(resp_headers.get("content-range"))
                        if total is None and resp_headers.get("content-length", "").isdigit():
                            if get_resp.status_code == 200:
                                total = int(resp_headers["content-length"])
                        if get_resp.status_code >= 400:
                            raise FluxaError(
                                code="UPSTREAM_ERROR",
                                message=f"Upstream server returned HTTP {get_resp.status_code}.",
                                status_code=502,
                                recovery="Ensure the media link is public and has not expired.",
                            )
                        return current_url, resp_headers, total
                except FluxaError:
                    raise
                except httpx.HTTPError as exc:
                    raise FluxaError(
                        code="UPSTREAM_UNREACHABLE",
                        message="Could not read headers from the remote media server.",
                        status_code=502,
                        recovery="Check the URL and try again.",
                    ) from exc

            if resp.status_code >= 400:
                raise FluxaError(
                    code="UPSTREAM_ERROR",
                    message=f"Upstream server returned HTTP {resp.status_code}.",
                    status_code=502,
                    recovery="Ensure the link is publicly accessible and has not expired.",
                )

            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            total = int(resp_headers["content-length"]) if resp_headers.get("content-length", "").isdigit() else None
            return current_url, resp_headers, total

    raise FluxaError(
        code="TOO_MANY_REDIRECTS",
        message="The URL exceeded the maximum number of allowed redirects.",
        status_code=502,
        recovery="Paste the direct final media URL instead.",
    )


class DirectMediaProvider(BasePlatformProvider):
    platform_id = "direct_mp4"
    platform_name = "Direct MP4"

    def __init__(self, platform_id: str = "direct_mp4", platform_name: str = "Direct MP4") -> None:
        self.platform_id = platform_id
        self.platform_name = platform_name

    async def analyze(self, url: str, settings: Settings) -> AnalyzeResponse:
        final_url, headers, total_bytes = await probe_direct_headers(url, settings)
        parsed = urlparse(final_url)
        mime_type = _clean_mime(headers.get("content-type"))
        path_lower = (parsed.path or "").lower()

        fmt = SUPPORTED_MIME_TO_FORMAT.get(mime_type)
        if fmt is None:
            if path_lower.endswith(".mp4") or path_lower.endswith(".m4v"):
                if mime_type in ("", "application/octet-stream", "binary/octet-stream"):
                    fmt = "mp4"
                    mime_type = "video/mp4"
            elif path_lower.endswith(".webm"):
                if mime_type in ("", "application/octet-stream", "binary/octet-stream"):
                    fmt = "webm"
                    mime_type = "video/webm"

        if fmt is None:
            return AnalyzeResponse(
                url=url,
                normalized_url=final_url,
                platform=PlatformInfo(
                    id="unknown",
                    name=parsed.hostname.removeprefix("www.") if parsed.hostname else "Unknown",
                    recognized=False,
                    integration_type="none",
                ),
                title=title_from_url_path(parsed.path, fallback="Unsupported resource"),
                downloadable=False,
                availability_status="unsupported",
                availability_message=(
                    f"This link returned '{mime_type or 'unknown content'}' rather than a direct MP4 or WebM video stream."
                ),
                recovery_hint="Provide a direct link to a public .mp4 or .webm file, or a supported platform URL.",
                qualities=[],
                analyzed_at=datetime.now(timezone.utc),
            )

        if total_bytes is not None and total_bytes > settings.max_file_size_bytes:
            raise FluxaError(
                code="FILE_TOO_LARGE",
                message=f"File exceeds the server limit of {settings.max_file_size_mb} MB.",
                status_code=413,
                recovery="Choose a smaller video file or raise MAX_FILE_SIZE_MB on the backend.",
            )

        pid = "direct_webm" if fmt == "webm" else "direct_mp4"
        pname = "Direct WebM" if fmt == "webm" else "Direct MP4"
        accept_ranges = "bytes" in (headers.get("accept-ranges") or "").lower()
        etag = headers.get("etag")
        title = title_from_url_path(parsed.path, fallback=f"{pname} Video")

        token = sign_download_token(
            build_token_payload(
                source_url=url,
                stream_url=final_url,
                platform_id=pid,
                platform_name=pname,
                title=title,
                quality_id="original",
                quality_label="Original",
                fmt=fmt,
                mime_type=mime_type or f"video/{fmt}",
                file_size_bytes=total_bytes,
                accept_ranges=accept_ranges,
                etag=etag,
            ),
            secret=settings.token_secret,
        )

        quality = QualityOption(
            id="original",
            label="Original",
            resolution=None,
            height=None,
            format=fmt,
            mime_type=mime_type or f"video/{fmt}",
            file_size_bytes=total_bytes,
            download_token=token,
        )

        return AnalyzeResponse(
            url=url,
            normalized_url=final_url,
            platform=PlatformInfo(
                id=pid,  # type: ignore[arg-type]
                name=pname,
                recognized=True,
                integration_type="direct_http",
            ),
            title=title,
            format=fmt,
            mime_type=mime_type or f"video/{fmt}",
            file_size_bytes=total_bytes,
            accept_ranges=accept_ranges,
            downloadable=True,
            availability_status="available",
            availability_message=(
                f"{pname} stream verified and ready to download"
                + (" with resumable byte-range support." if accept_ranges else ".")
            ),
            preview_url=final_url,
            qualities=[quality],
            analyzed_at=datetime.now(timezone.utc),
        )
