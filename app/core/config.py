from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "FLUXA"
    app_version: str = "1.0.0"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "sqlite+aiosqlite:///./fluxa.db"
    redis_url: str = ""

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173"
    api_auth_token: str = ""
    token_secret: str = "change-me-in-production-fluxa-hmac-secret"

    storage_dir: str = "./storage"
    max_file_size_mb: int = 2048
    storage_limit_mb: int = 10240
    request_timeout_seconds: float = 20.0
    download_timeout_seconds: float = 1800.0
    download_chunk_size_bytes: int = 262144
    max_redirect_hops: int = 5

    analyze_rate_limit_per_min: int = 30
    download_rate_limit_per_min: int = 20

    # Security flags (keep allow_private_urls False in production)
    allow_private_urls: bool = False
    require_https: bool = False

    # Official API credentials (backend-only secrets)
    youtube_api_key: str = ""
    vimeo_access_token: str = ""
    enable_oembed_metadata: bool = True

    # Optional user-provided Netscape cookies file for authorized yt-dlp access (never scraped)
    ytdlp_cookies_file: str = ""

    # Orphaned temp file cleanup TTL (hours)
    temp_cleanup_ttl_hours: int = 24

    @field_validator("max_file_size_mb", "storage_limit_mb", "max_redirect_hops")
    @classmethod
    def must_be_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Value must be >= 1")
        return value

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def storage_limit_bytes(self) -> int:
        return self.storage_limit_mb * 1024 * 1024

    @property
    def storage_path(self) -> Path:
        return Path(self.storage_dir).resolve()

    @property
    def tmp_path(self) -> Path:
        return self.storage_path / "tmp"

    @property
    def library_path(self) -> Path:
        return self.storage_path / "library"

    @property
    def thumbnails_path(self) -> Path:
        return self.storage_path / "thumbnails"

    @property
    def subtitles_path(self) -> Path:
        return self.storage_path / "subtitles"

    @property
    def auth_required(self) -> bool:
        return bool(self.api_auth_token.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
