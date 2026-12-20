import httpx

from app.core.config import Settings
from app.schemas.analyze import AnalyzeResponse
from app.services.platforms.base import BasePlatformProvider


class RestrictedSocialProvider(BasePlatformProvider):
    def __init__(
        self,
        platform_id: str,
        platform_name: str,
        oembed_endpoint: str | None = None,
        oembed_url_param: str = "url",
        reason: str | None = None,
    ) -> None:
        self.platform_id = platform_id
        self.platform_name = platform_name
        self.oembed_endpoint = oembed_endpoint
        self.oembed_url_param = oembed_url_param
        self.reason = reason or (
            f"Platform recognized as {platform_name}, but no authorized direct download API "
            "is available. FLUXA never bypasses login walls, DRM, or platform restrictions."
        )

    async def analyze(self, url: str, settings: Settings) -> AnalyzeResponse:
        if settings.enable_oembed_metadata and self.oembed_endpoint:
            timeout = httpx.Timeout(min(settings.request_timeout_seconds, 8.0))
            try:
                async with httpx.AsyncClient(timeout=timeout) as client:
                    resp = await client.get(
                        self.oembed_endpoint,
                        params={self.oembed_url_param: url},
                    )
                if resp.status_code == 200:
                    data = resp.json()
                    title = data.get("title") or f"{self.platform_name} Media"
                    return self._restricted_response(
                        url=url,
                        integration_type="oembed",
                        title=str(title)[:200],
                        author=data.get("author_name"),
                        thumbnail_url=data.get("thumbnail_url"),
                        availability_status="metadata_only",
                        message=(
                            f"{self.platform_name} metadata retrieved via official oEmbed. "
                            "Direct downloading is not authorized through this integration."
                        ),
                        recovery_hint=(
                            f"Export authorized media directly from {self.platform_name}, or paste a direct MP4/WebM link."
                        ),
                    )
            except Exception:
                pass

        return self._restricted_response(
            url=url,
            integration_type="none",
            title=f"{self.platform_name} URL",
            availability_status="restricted",
            message=self.reason,
            recovery_hint=(
                f"Download media you own directly from {self.platform_name}, or paste a direct MP4/WebM link."
            ),
        )


def build_social_providers() -> dict[str, RestrictedSocialProvider]:
    return {
        "instagram": RestrictedSocialProvider("instagram", "Instagram"),
        "facebook": RestrictedSocialProvider("facebook", "Facebook"),
        "tiktok": RestrictedSocialProvider(
            "tiktok",
            "TikTok",
            oembed_endpoint="https://www.tiktok.com/oembed",
        ),
        "x": RestrictedSocialProvider(
            "x",
            "X",
            oembed_endpoint="https://publish.twitter.com/oembed",
        ),
        "reddit": RestrictedSocialProvider("reddit", "Reddit"),
        "twitch": RestrictedSocialProvider("twitch", "Twitch"),
    }
