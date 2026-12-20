import platform

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_download_manager
from app.core.config import Settings
from app.database.session import get_db_session
from app.repositories.download_repo import DownloadRepository
from app.schemas.common import HealthResponse
from app.services.media_probe import ffmpeg_available, ffprobe_available
from app.services.platforms.ytdlp_provider import (
    yt_dlp_available,
    yt_dlp_extractor_counts,
    yt_dlp_version,
)
from app.workers.download_manager import DownloadManager

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    manager: DownloadManager = Depends(get_download_manager),
) -> HealthResponse:
    db_status = "connected"
    status = "ok"
    queued = 0
    try:
        await session.execute(text("SELECT 1"))
        counts = await DownloadRepository(session).counts()
        queued = counts.get("queued", 0)
    except Exception:
        db_status = "error"
        status = "degraded"

    working_exts, total_exts = yt_dlp_extractor_counts()
    return HealthResponse(
        status=status,  # type: ignore[arg-type]
        version=settings.app_version,
        database=db_status,
        python_version=platform.python_version(),
        ffmpeg_available=ffmpeg_available(),
        ffprobe_available=ffprobe_available(),
        ytdlp_available=yt_dlp_available(),
        ytdlp_version=yt_dlp_version(),
        ytdlp_extractors_working=working_exts,
        ytdlp_extractors_total=total_exts,
        storage_dir=settings.storage_path.name,
        auth_required=settings.auth_required,
        active_downloads=manager.active_count,
        queued_downloads=queued,
    )
