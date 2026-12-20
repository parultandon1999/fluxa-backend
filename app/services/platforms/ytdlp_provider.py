import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from app.core.config import Settings
from app.core.errors import FluxaError
from app.schemas.analyze import (
    AnalyzeResponse,
    PlatformInfo,
    PlaylistAnalyzeResponse,
    PlaylistEntry,
    QualityOption,
    SubtitleOption,
)
from app.services.platforms.base import BasePlatformProvider, build_token_payload
from app.utils.url_tokens import sign_download_token

logger = logging.getLogger(__name__)

TARGET_HEIGHTS = [1080, 720, 480, 360]

LANG_LABELS = {
    "en": "English",
    "en-us": "English (US)",
    "en-gb": "English (UK)",
    "hi": "Hindi",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "ru": "Russian",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "zh-hans": "Chinese (Simplified)",
    "ar": "Arabic",
    "it": "Italian",
    "nl": "Dutch",
    "tr": "Turkish",
    "id": "Indonesian",
}


def yt_dlp_available() -> bool:
    try:
        import yt_dlp  # noqa: F401

        return True
    except ImportError:
        return False


_EXTRACTOR_COUNTS_CACHE: Optional[tuple[int, int]] = None


def yt_dlp_extractor_counts() -> tuple[int, int]:
    """Return (working_count, total_count) of extractors bundled in yt-dlp."""
    global _EXTRACTOR_COUNTS_CACHE
    if _EXTRACTOR_COUNTS_CACHE is not None:
        return _EXTRACTOR_COUNTS_CACHE
    try:
        import yt_dlp

        exts = yt_dlp.extractor.list_extractors(age_limit=None)
        working = sum(1 for e in exts if e.working())
        _EXTRACTOR_COUNTS_CACHE = (working, len(exts))
        return _EXTRACTOR_COUNTS_CACHE
    except Exception:
        return (0, 0)


def yt_dlp_version() -> Optional[str]:
    try:
        import yt_dlp

        return str(yt_dlp.version.__version__)
    except Exception:
        return None


def is_playlist_url(url: str) -> bool:
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    path = (parsed.path or "").lower()
    if "/playlist" in path and "list" in qs:
        return True
    if "list" in qs and "v" not in qs:
        return True
    return False


def _cookiefile_if_valid(settings: Settings) -> Optional[str]:
    raw = (settings.ytdlp_cookies_file or "").strip()
    if not raw:
        return None
    p = Path(raw)
    if p.exists() and p.is_file():
        return str(p)
    return None


def format_selector_for_quality(quality_id: str) -> str:
    """Build a reliable H.264/MP4-first yt-dlp format selector for browser HTML5 playback."""
    q = (quality_id or "original").lower().strip()
    if q.startswith("audio"):
        if "m4a" in q:
            return "ba[ext=m4a]/ba/bestaudio/best"
        return "ba/bestaudio/best"

    height: Optional[int] = None
    if q.endswith("p") and q[:-1].isdigit():
        height = int(q[:-1])

    if height:
        return (
            f"bv*[height<={height}][vcodec^=avc1][ext=mp4]+ba[ext=m4a]/"
            f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
            f"b[height<={height}][ext=mp4]/"
            f"bv*[height<={height}]+ba/"
            f"b[height<={height}]/"
            f"best[height<={height}]/best"
        )
    return (
        "bv*[vcodec^=avc1][ext=mp4]+ba[ext=m4a]/"
        "bv*[ext=mp4]+ba[ext=m4a]/"
        "b[ext=mp4]/"
        "bv*+ba/b/best"
    )


def friendly_ytdlp_error(exc: Exception) -> tuple[str, str]:
    raw = str(exc)
    low = raw.lower()
    if "drm" in low:
        return (
            "This video is DRM-protected and cannot be downloaded.",
            "FLUXA never bypasses DRM protection. Try an unprotected public video URL.",
        )
    if "private" in low or "login" in low or "sign in" in low or "cookies" in low:
        return (
            "This video requires login or is private.",
            "Verify the link is publicly accessible without authentication.",
        )
    if "geo" in low or "country" in low or "not available in your country" in low:
        return (
            "This video is geo-restricted in this server's region.",
            "Choose a video accessible from this network location.",
        )
    if "unavailable" in low or "removed" in low or "deleted" in low or "404" in low:
        return (
            "This video is unavailable, deleted, or the link is invalid.",
            "Double-check the URL in your browser and try again.",
        )
    if "impersonat" in low:
        return (
            "This site requires browser impersonation which failed on the server.",
            "Ensure curl-cffi is installed in the backend environment and retry.",
        )
    if "429" in low or "rate limit" in low or "too many requests" in low:
        return (
            "The source temporarily rate-limited this request.",
            "Wait a minute and try analyzing the link again.",
        )
    if "unsupported url" in low:
        return (
            "This URL is not recognized as a supported video page.",
            "Paste a direct video page link (YouTube, Vimeo, Instagram, TikTok, X, Reddit, Twitch, etc.) or direct MP4/WebM URL.",
        )
    cleaned = raw.replace("ERROR:", "").strip()
    if len(cleaned) > 220:
        cleaned = cleaned[:217] + "..."
    return (
        cleaned or "Could not extract media information from this URL.",
        "Confirm the link opens in a browser and try again.",
    )


def _estimate_size(fmt: Dict[str, Any]) -> Optional[int]:
    val = fmt.get("filesize") or fmt.get("filesize_approx")
    if isinstance(val, (int, float)) and val > 0:
        return int(val)
    return None


def _pick_best_audio_size(formats: List[Dict[str, Any]]) -> int:
    audio_only = [
        f
        for f in formats
        if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none") and not f.get("has_drm")
    ]
    if not audio_only:
        return 0
    m4a = [f for f in audio_only if f.get("ext") == "m4a"]
    candidates = m4a or audio_only
    candidates.sort(key=lambda f: float(f.get("abr") or f.get("tbr") or 0.0), reverse=True)
    return _estimate_size(candidates[0]) or 0


def _extract_subtitles(info: Dict[str, Any]) -> List[SubtitleOption]:
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    results: List[SubtitleOption] = []
    seen: set[str] = set()

    def _add(source: dict, is_auto: bool) -> None:
        for lang_code in source.keys():
            if not isinstance(lang_code, str) or lang_code == "live_chat":
                continue
            code = lang_code.strip()
            low = code.lower()
            if low in seen or len(code) > 20:
                continue
            if is_auto and low not in ("en", "en-us", "en-gb", "hi", "es", "fr", "de", "pt", "ja", "ko"):
                continue
            seen.add(low)
            label = LANG_LABELS.get(low, code.upper())
            if is_auto:
                label = f"{label} (auto)"
            results.append(SubtitleOption(lang=code, label=label, is_auto=is_auto))

    if isinstance(manual, dict):
        _add(manual, False)
    if isinstance(auto, dict):
        _add(auto, True)

    results.sort(key=lambda s: (s.is_auto, 0 if s.lang.lower().startswith("en") else 1, s.label))
    return results[:20]


def _build_audio_options(
    formats: List[Dict[str, Any]],
    duration: Optional[float],
    source_url: str,
    platform_id: str,
    platform_name: str,
    title: str,
    thumbnail_url: Optional[str],
    settings: Settings,
) -> List[QualityOption]:
    has_audio = any(
        f.get("acodec") not in (None, "none") and not f.get("has_drm") for f in formats
    )
    if not has_audio and formats:
        return []

    def est_bytes(kbps: int) -> Optional[int]:
        if duration and duration > 0:
            return int((kbps * 1000 / 8) * duration)
        return None

    presets = [
        ("audio_mp3_192", "MP3 192 kbps", "mp3", "audio/mpeg", 192, "ba/bestaudio/best"),
        ("audio_mp3_320", "MP3 320 kbps", "mp3", "audio/mpeg", 320, "ba/bestaudio/best"),
        ("audio_m4a", "M4A Audio", "m4a", "audio/mp4", 128, "ba[ext=m4a]/ba/bestaudio/best"),
    ]
    out: List[QualityOption] = []
    for q_id, label, fmt, mime, kbps, selector in presets:
        size = est_bytes(kbps)
        token = sign_download_token(
            {
                **build_token_payload(
                    source_url=source_url,
                    stream_url=source_url,
                    platform_id=platform_id,
                    platform_name=platform_name,
                    title=title,
                    quality_id=q_id,
                    quality_label=label,
                    fmt=fmt,
                    mime_type=mime,
                    file_size_bytes=size,
                    accept_ranges=True,
                    thumbnail_url=thumbnail_url,
                ),
                "engine": "ytdlp",
                "media_kind": "audio",
                "audio_bitrate": str(kbps),
                "format_selector": selector,
            },
            secret=settings.token_secret,
        )
        out.append(
            QualityOption(
                id=q_id,
                label=label,
                kind="audio",
                resolution=None,
                height=None,
                bitrate_kbps=kbps,
                format=fmt,
                mime_type=mime,
                file_size_bytes=size,
                download_token=token,
            )
        )
    return out


def _build_quality_options(
    info: Dict[str, Any],
    source_url: str,
    platform_id: str,
    platform_name: str,
    title: str,
    thumbnail_url: Optional[str],
    settings: Settings,
) -> tuple[List[QualityOption], Optional[str], Optional[int], Optional[int], Optional[str], Optional[int]]:
    formats: List[Dict[str, Any]] = [
        f
        for f in (info.get("formats") or [])
        if isinstance(f, dict) and not f.get("has_drm")
    ]
    duration = float(info["duration"]) if isinstance(info.get("duration"), (int, float)) else None
    audio_options = _build_audio_options(
        formats, duration, source_url, platform_id, platform_name, title, thumbnail_url, settings
    )

    video_formats = [
        f
        for f in formats
        if f.get("vcodec") not in (None, "none")
        and isinstance(f.get("height"), int)
        and f["height"] > 0
        and f.get("protocol") not in ("mhtml",)
    ]

    if not video_formats:
        # Check whether this is a true audio-only resource (e.g. SoundCloud, Bandcamp, Mixcloud)
        info_ext = str(info.get("ext") or "").lower()
        audio_only_streams = [
            f
            for f in formats
            if f.get("acodec") not in (None, "none") and f.get("vcodec") == "none"
        ]
        is_audio_only = (
            info.get("vcodec") == "none"
            or info_ext in ("mp3", "m4a", "opus", "ogg", "wav", "flac", "aac")
            or (bool(audio_only_streams) and not any(f.get("vcodec") not in (None, "none") for f in formats))
        )
        if is_audio_only and audio_options:
            top_audio = audio_options[0]
            return (
                audio_options,
                None,
                None,
                None,
                top_audio.format,
                top_audio.file_size_bytes,
            )

        ext = info_ext or "mp4"
        if ext not in ("mp4", "webm", "m4v", "mov", "mkv"):
            ext = "mp4"
        mime = f"video/{'webm' if ext == 'webm' else 'mp4'}"
        size = _estimate_size(info)
        selector = format_selector_for_quality("original")
        token = sign_download_token(
            {
                **build_token_payload(
                    source_url=source_url,
                    stream_url=source_url,
                    platform_id=platform_id,
                    platform_name=platform_name,
                    title=title,
                    quality_id="original",
                    quality_label="Original",
                    fmt=ext,
                    mime_type=mime,
                    file_size_bytes=size,
                    accept_ranges=True,
                    thumbnail_url=thumbnail_url,
                ),
                "engine": "ytdlp",
                "media_kind": "video",
                "format_selector": selector,
            },
            secret=settings.token_secret,
        )
        return (
            [
                QualityOption(
                    id="original",
                    label="Original",
                    kind="video",
                    resolution=None,
                    height=None,
                    format=ext,
                    mime_type=mime,
                    file_size_bytes=size,
                    download_token=token,
                ),
                *audio_options,
            ],
            None,
            None,
            None,
            ext,
            size,
        )

    best_audio_size = _pick_best_audio_size(formats)

    def total_est(fmt: Dict[str, Any]) -> Optional[int]:
        vsize = _estimate_size(fmt)
        if vsize is None:
            return None
        needs_audio = fmt.get("acodec") in (None, "none")
        return vsize + (best_audio_size if needs_audio else 0)

    highest = max(video_formats, key=lambda f: (int(f["height"]), float(f.get("tbr") or 0.0)))
    max_height = int(highest["height"])
    max_width = int(highest["width"]) if isinstance(highest.get("width"), int) else None

    options: List[QualityOption] = []
    seen_heights: set[int] = set()

    def make_option(q_id: str, label: str, fmt: Dict[str, Any], selector: str) -> QualityOption:
        w = fmt.get("width")
        h = fmt.get("height")
        res = f"{w}x{h}" if isinstance(w, int) and isinstance(h, int) else (f"{h}p" if h else None)
        ext = "mp4"
        mime = "video/mp4"
        est_size = total_est(fmt)
        token = sign_download_token(
            {
                **build_token_payload(
                    source_url=source_url,
                    stream_url=source_url,
                    platform_id=platform_id,
                    platform_name=platform_name,
                    title=title,
                    quality_id=q_id,
                    quality_label=label,
                    fmt=ext,
                    mime_type=mime,
                    file_size_bytes=est_size,
                    accept_ranges=True,
                    thumbnail_url=thumbnail_url,
                ),
                "engine": "ytdlp",
                "media_kind": "video",
                "format_selector": selector,
            },
            secret=settings.token_secret,
        )
        return QualityOption(
            id=q_id,
            label=label,
            kind="video",
            resolution=res,
            height=int(h) if isinstance(h, int) else None,
            format=ext,
            mime_type=mime,
            file_size_bytes=est_size,
            download_token=token,
        )

    if max_height > 1080:
        options.append(
            make_option(
                "original",
                "Original",
                highest,
                format_selector_for_quality("original"),
            )
        )
        seen_heights.add(max_height)

    for target_h in TARGET_HEIGHTS:
        exact_or_tier = [
            f
            for f in video_formats
            if int(f["height"]) <= target_h + 20 and int(f["height"]) >= int(target_h * 0.8)
        ]
        if not exact_or_tier:
            continue
        exact_or_tier.sort(
            key=lambda f: (
                int(f["height"]),
                1 if str(f.get("vcodec") or "").startswith("avc1") else 0,
                1 if f.get("ext") == "mp4" else 0,
                float(f.get("tbr") or f.get("vbr") or 0.0),
            ),
            reverse=True,
        )
        chosen = exact_or_tier[0]
        actual_h = int(chosen["height"])
        if actual_h in seen_heights:
            continue
        seen_heights.add(actual_h)
        options.append(
            make_option(
                f"{target_h}p",
                f"{target_h}p",
                chosen,
                format_selector_for_quality(f"{target_h}p"),
            )
        )

    if not options:
        label = f"{max_height}p" if max_height <= 1080 else "Original"
        options.append(
            make_option(
                label.lower(),
                label,
                highest,
                format_selector_for_quality(label.lower()),
            )
        )

    top_opt = options[0]
    return (
        [*options, *audio_options],
        top_opt.resolution or (f"{max_width}x{max_height}" if max_width else f"{max_height}p"),
        max_width,
        max_height,
        top_opt.format,
        top_opt.file_size_bytes,
    )


def _extract_info_sync(url: str, timeout: float, cookiefile: Optional[str] = None) -> Dict[str, Any]:
    import yt_dlp

    opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "allow_unplayable_formats": False,
        "socket_timeout": max(5.0, min(timeout, 25.0)),
        "extract_flat": False,
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not isinstance(info, dict):
            raise RuntimeError("No metadata returned by extractor.")
        if info.get("entries"):
            entries = [e for e in info["entries"] if isinstance(e, dict)]
            if not entries:
                raise RuntimeError("No downloadable entries found at this URL.")
            return entries[0]
        return info


def _extract_playlist_sync(
    url: str,
    timeout: float,
    cookiefile: Optional[str] = None,
    max_items: int = 50,
) -> Dict[str, Any]:
    import yt_dlp

    opts: Dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlistend": max_items,
        "socket_timeout": max(5.0, min(timeout, 25.0)),
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
        if not isinstance(info, dict):
            raise RuntimeError("No playlist metadata returned.")
        return info


def _find_progressive_preview_url(info: Dict[str, Any]) -> Optional[str]:
    formats = info.get("formats") or []
    progressive = [
        f
        for f in formats
        if isinstance(f, dict)
        and not f.get("has_drm")
        and f.get("ext") in ("mp4", "webm")
        and f.get("vcodec") not in (None, "none")
        and f.get("acodec") not in (None, "none")
        and str(f.get("url") or "").startswith(("http://", "https://"))
        and f.get("protocol") in ("http", "https")
    ]
    if not progressive:
        return None
    progressive.sort(key=lambda f: int(f.get("height") or 0), reverse=True)
    return str(progressive[0]["url"])


class YtDlpProvider(BasePlatformProvider):
    def __init__(self, platform_id: str, platform_name: str) -> None:
        self.platform_id = platform_id
        self.platform_name = platform_name

    async def analyze_playlist(self, url: str, settings: Settings) -> PlaylistAnalyzeResponse:
        if not yt_dlp_available():
            raise FluxaError("YTDLP_MISSING", "yt-dlp is not installed.", 500)
        cookiefile = _cookiefile_if_valid(settings)
        try:
            info = await asyncio.to_thread(
                _extract_playlist_sync, url, settings.request_timeout_seconds, cookiefile
            )
        except Exception as exc:
            msg, hint = friendly_ytdlp_error(exc)
            raise FluxaError("PLAYLIST_ERROR", msg, 422, recovery=hint) from exc

        raw_entries = info.get("entries") or []
        entries: List[PlaylistEntry] = []
        for idx, item in enumerate(raw_entries):
            if not isinstance(item, dict):
                continue
            item_url = item.get("url") or item.get("webpage_url")
            item_id = str(item.get("id") or f"item-{idx + 1}")
            if not item_url:
                continue
            item_url_str = str(item_url)
            if not item_url_str.startswith(("http://", "https://")):
                # Build YouTube watch URL if extractor returned bare video id
                if self.platform_id == "youtube" and item.get("id"):
                    item_url_str = f"https://www.youtube.com/watch?v={item['id']}"
                else:
                    continue
            thumbs = item.get("thumbnails") or []
            thumb = item.get("thumbnail") or (thumbs[-1].get("url") if thumbs and isinstance(thumbs[-1], dict) else None)
            dur = float(item["duration"]) if isinstance(item.get("duration"), (int, float)) else None
            entries.append(
                PlaylistEntry(
                    id=item_id,
                    title=str(item.get("title") or f"Video {idx + 1}")[:200],
                    url=item_url_str,
                    duration_seconds=dur,
                    thumbnail_url=str(thumb) if thumb else None,
                    uploader=str(item.get("uploader") or item.get("channel")) if (item.get("uploader") or item.get("channel")) else None,
                )
            )

        if not entries:
            raise FluxaError(
                "PLAYLIST_EMPTY",
                "No accessible videos were found in this playlist.",
                422,
                recovery="Ensure the playlist is public and contains playable items.",
            )

        return PlaylistAnalyzeResponse(
            url=url,
            title=str(info.get("title") or "Playlist")[:200],
            uploader=str(info.get("uploader") or info.get("channel")) if (info.get("uploader") or info.get("channel")) else None,
            entry_count=len(entries),
            entries=entries,
        )

    async def analyze(self, url: str, settings: Settings) -> AnalyzeResponse:
        if not yt_dlp_available():
            raise FluxaError(
                code="YTDLP_MISSING",
                message="yt-dlp is not installed on the backend server.",
                status_code=500,
                recovery="Run 'pip install yt-dlp' in the backend virtual environment and restart.",
            )

        cookiefile = _cookiefile_if_valid(settings)

        # If a pure playlist URL is submitted, return lightweight playlist hint cleanly
        if is_playlist_url(url):
            try:
                pl = await self.analyze_playlist(url, settings)
                first = pl.entries[0]
                return AnalyzeResponse(
                    url=url,
                    normalized_url=url,
                    platform=PlatformInfo(
                        id=self.platform_id,  # type: ignore[arg-type]
                        name=self.platform_name,
                        recognized=self.platform_id != "unknown",
                        integration_type="ytdlp",
                    ),
                    title=pl.title,
                    author=pl.uploader,
                    thumbnail_url=first.thumbnail_url,
                    duration_seconds=None,
                    downloadable=False,
                    availability_status="metadata_only",
                    availability_message=f"Playlist detected with {pl.entry_count} video(s). Open the selector to choose which items to queue.",
                    recovery_hint="Click 'Browse Playlist' to select and queue videos.",
                    is_playlist=True,
                    playlist_count=pl.entry_count,
                    qualities=[],
                    analyzed_at=datetime.now(timezone.utc),
                )
            except FluxaError:
                pass

        try:
            info = await asyncio.to_thread(
                _extract_info_sync, url, settings.request_timeout_seconds, cookiefile
            )
        except Exception as exc:
            msg, hint = friendly_ytdlp_error(exc)
            logger.info("yt-dlp analysis failed for %s: %s", self.platform_id, msg)
            is_unsupported = "unsupported url" in str(exc).lower()
            is_restricted = any(
                k in str(exc).lower() for k in ("drm", "private", "login", "sign in", "geo")
            )
            return self._restricted_response(
                url=url,
                integration_type="ytdlp",
                title=f"{self.platform_name} URL",
                availability_status=(
                    "unsupported" if is_unsupported else "restricted" if is_restricted else "unreachable"
                ),
                message=msg,
                recovery_hint=hint,
            )

        raw_formats = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
        has_playable_non_drm = any(not f.get("has_drm") for f in raw_formats) or bool(info.get("url"))
        if raw_formats and not has_playable_non_drm:
            return self._restricted_response(
                url=url,
                integration_type="ytdlp",
                title=str(info.get("title") or f"{self.platform_name} Media")[:200],
                author=info.get("uploader") or info.get("channel"),
                thumbnail_url=info.get("thumbnail"),
                availability_status="restricted",
                message="This media appears to be DRM-protected and cannot be downloaded.",
                recovery_hint="FLUXA never bypasses DRM protection. Try an unprotected public video URL.",
            )

        if info.get("is_live"):
            return self._restricted_response(
                url=url,
                integration_type="ytdlp",
                title=str(info.get("title") or f"{self.platform_name} Live Stream")[:200],
                author=info.get("uploader") or info.get("channel"),
                thumbnail_url=info.get("thumbnail"),
                availability_status="restricted",
                message="Live streams cannot be queued as bounded video downloads while broadcasting.",
                recovery_hint="Wait until the live broadcast ends and try analyzing the VOD link.",
            )

        title = str(info.get("title") or f"{self.platform_name} Video")[:200]
        author = info.get("uploader") or info.get("channel") or info.get("creator")
        thumbnail = info.get("thumbnail")
        duration = float(info["duration"]) if isinstance(info.get("duration"), (int, float)) else None

        qualities, resolution, width, height, fmt, est_size = _build_quality_options(
            info=info,
            source_url=url,
            platform_id=self.platform_id,
            platform_name=self.platform_name,
            title=title,
            thumbnail_url=thumbnail,
            settings=settings,
        )
        subtitles = _extract_subtitles(info)
        preview_url = _find_progressive_preview_url(info)
        video_count = sum(1 for q in qualities if q.kind == "video")
        audio_count = sum(1 for q in qualities if q.kind == "audio")

        return AnalyzeResponse(
            url=url,
            normalized_url=url,
            platform=PlatformInfo(
                id=self.platform_id,  # type: ignore[arg-type]
                name=self.platform_name,
                recognized=self.platform_id != "unknown",
                integration_type="ytdlp",
            ),
            title=title,
            author=str(author) if author else None,
            thumbnail_url=str(thumbnail) if thumbnail else None,
            duration_seconds=duration,
            resolution=resolution,
            width=width,
            height=height,
            format=fmt,
            mime_type=f"video/{'webm' if fmt == 'webm' else 'mp4'}",
            file_size_bytes=est_size,
            accept_ranges=True,
            downloadable=True,
            availability_status="available",
            availability_message=(
                f"Ready to download via yt-dlp. {video_count} video and {audio_count} audio option(s) found."
            ),
            recovery_hint=None,
            preview_url=preview_url,
            qualities=qualities,
            subtitles=subtitles,
            analyzed_at=datetime.now(timezone.utc),
        )
