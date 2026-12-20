from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.repositories.history_repo import HistoryRepository
from app.repositories.library_repo import LibraryRepository
from app.repositories.settings_repo import SettingsRepository
from app.schemas.settings import SettingsResponse, UpdateSettingsRequest
from app.workers.download_manager import DownloadManager


class SettingsService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        manager: DownloadManager,
    ) -> None:
        self.repo = SettingsRepository(session)
        self.library_repo = LibraryRepository(session)
        self.history_repo = HistoryRepository(session)
        self.settings = settings
        self.manager = manager

    async def get_settings(self) -> SettingsResponse:
        row = await self.repo.get_or_create()
        lib_count, lib_bytes = await self.library_repo.storage_stats()
        hist_count = await self.history_repo.count_all()
        return SettingsResponse(
            max_concurrent_downloads=row.max_concurrent_downloads,
            default_quality=row.default_quality,  # type: ignore[arg-type]
            auto_retry=row.auto_retry,
            max_retries=row.max_retries,
            filename_format=row.filename_format,  # type: ignore[arg-type]
            clipboard_suggestions=row.clipboard_suggestions,
            max_file_size_mb=self.settings.max_file_size_mb,
            storage_limit_mb=self.settings.storage_limit_mb,
            storage_used_bytes=lib_bytes,
            library_count=lib_count,
            history_count=hist_count,
        )

    async def update_settings(self, req: UpdateSettingsRequest) -> SettingsResponse:
        row = await self.repo.get_or_create()
        if req.max_concurrent_downloads is not None:
            row.max_concurrent_downloads = req.max_concurrent_downloads
        if req.default_quality is not None:
            row.default_quality = req.default_quality
        if req.auto_retry is not None:
            row.auto_retry = req.auto_retry
        if req.max_retries is not None:
            row.max_retries = req.max_retries
        if req.filename_format is not None:
            row.filename_format = req.filename_format
        if req.clipboard_suggestions is not None:
            row.clipboard_suggestions = req.clipboard_suggestions
        await self.repo.save(row)

        self.manager.apply_runtime_settings(
            max_concurrent_downloads=row.max_concurrent_downloads,
            auto_retry=row.auto_retry,
            max_retries=row.max_retries,
        )
        return await self.get_settings()
