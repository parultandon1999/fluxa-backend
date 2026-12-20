from app.core.config import Settings
from app.core.errors import FluxaError
from app.core.security import validate_remote_url
from app.schemas.analyze import AnalyzeResponse, PlaylistAnalyzeResponse
from app.services.platforms.detector import detect_platform
from app.services.platforms.direct import DirectMediaProvider
from app.services.platforms.ytdlp_provider import YtDlpProvider, yt_dlp_available

YTDLP_PLATFORM_NAMES = {
    "youtube": "YouTube",
    "instagram": "Instagram",
    "facebook": "Facebook",
    "tiktok": "TikTok",
    "x": "X",
    "vimeo": "Vimeo",
    "reddit": "Reddit",
    "twitch": "Twitch",
}


class UrlAnalyzerService:
    def __init__(self) -> None:
        self._direct = DirectMediaProvider()

    async def analyze(self, raw_url: str, settings: Settings) -> AnalyzeResponse:
        normalized = await validate_remote_url(raw_url, settings)
        detected = detect_platform(normalized)

        # Direct .mp4 / .webm file URLs go straight to the fast HTTP Range prober
        if detected.id in ("direct_mp4", "direct_webm"):
            return await self._direct.analyze(normalized, settings)

        # Known primary platforms and recognized yt-dlp hosts go straight to yt-dlp
        if detected.id in YTDLP_PLATFORM_NAMES:
            return await YtDlpProvider(detected.id, YTDLP_PLATFORM_NAMES[detected.id]).analyze(
                normalized, settings
            )

        if detected.recognized and yt_dlp_available():
            return await YtDlpProvider("unknown", detected.name).analyze(normalized, settings)

        # For unknown hosts: probe direct media headers first, catching upstream HEAD/TLS errors
        # so yt-dlp can still handle any of its 1,600+ supported sites that block bare HEAD probes.
        direct_res: AnalyzeResponse | None = None
        direct_err: FluxaError | None = None
        try:
            direct_res = await self._direct.analyze(normalized, settings)
            if direct_res.downloadable:
                return direct_res
        except FluxaError as exc:
            # Never bypass SSRF / invalid URL / file-size policy errors
            if exc.code in ("INVALID_URL", "SSRF_BLOCKED", "HTTPS_REQUIRED", "FILE_TOO_LARGE"):
                raise
            direct_err = exc

        if yt_dlp_available() and not settings.allow_private_urls:
            ytdlp_res = await YtDlpProvider(detected.id, detected.name).analyze(normalized, settings)
            if ytdlp_res.downloadable or ytdlp_res.is_playlist:
                return ytdlp_res
            # Preserve honest yt-dlp diagnostics (login required, geo-restricted, DRM, etc.)
            if ytdlp_res.availability_status in ("restricted", "unreachable"):
                return ytdlp_res

        if direct_res is not None:
            return direct_res
        if direct_err is not None:
            raise direct_err

        return await self._direct.analyze(normalized, settings)

    async def analyze_playlist(self, raw_url: str, settings: Settings) -> PlaylistAnalyzeResponse:
        normalized = await validate_remote_url(raw_url, settings)
        detected = detect_platform(normalized)
        name = YTDLP_PLATFORM_NAMES.get(detected.id, detected.name)
        return await YtDlpProvider(detected.id, name).analyze_playlist(normalized, settings)
