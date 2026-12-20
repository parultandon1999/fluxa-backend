from pathlib import Path
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import FluxaError
from app.core.security import sanitize_filename
from app.models.media_item import MediaItem
from app.repositories.library_repo import LibraryRepository
from app.schemas.library import LibraryListResponse, MediaItemResponse
from app.services.storage import StorageService


def to_media_response(item: MediaItem) -> MediaItemResponse:
    thumb_available = bool(item.thumbnail_name)
    sub_available = bool(item.subtitle_name)
    return MediaItemResponse(
        id=item.id,
        job_id=item.job_id,
        title=item.title,
        filename=item.filename,
        platform_id=item.platform_id,  # type: ignore[arg-type]
        platform_name=item.platform_name,
        source_url=item.source_url,
        media_kind="audio" if getattr(item, "media_kind", "video") == "audio" else "video",
        format=item.format,
        mime_type=item.mime_type,
        file_size_bytes=item.file_size_bytes,
        duration_seconds=item.duration_seconds,
        resolution=item.resolution,
        width=item.width,
        height=item.height,
        codec=item.codec,
        thumbnail_available=thumb_available,
        subtitle_available=sub_available,
        subtitle_lang=getattr(item, "subtitle_lang", None),
        stream_url=f"/api/v1/library/{item.id}/stream",
        download_url=f"/api/v1/library/{item.id}/stream?download=1",
        thumbnail_url=f"/api/v1/library/{item.id}/thumbnail" if thumb_available else None,
        subtitle_url=f"/api/v1/library/{item.id}/subtitles" if sub_available else None,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


class LibraryService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        storage: StorageService,
    ) -> None:
        self.repo = LibraryRepository(session)
        self.settings = settings
        self.storage = storage

    async def list_items(
        self,
        search: Optional[str] = None,
        sort: str = "date",
        order: str = "desc",
        recent_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> LibraryListResponse:
        items, total, total_bytes = await self.repo.list_items(
            search=search,
            sort=sort,
            order=order,
            recent_only=recent_only,
            limit=limit,
            offset=offset,
        )
        return LibraryListResponse(
            items=[to_media_response(i) for i in items],
            total=total,
            total_size_bytes=total_bytes,
            storage_limit_bytes=self.settings.storage_limit_bytes,
        )

    async def get_item(self, file_id: str) -> MediaItem:
        item = await self.repo.get(file_id)
        if item is None:
            raise FluxaError(
                code="MEDIA_NOT_FOUND",
                message="Library item was not found.",
                status_code=404,
                recovery="Refresh the Media Library to view available files.",
            )
        return item

    async def rename_item(self, file_id: str, new_title: str) -> MediaItemResponse:
        item = await self.get_item(file_id)
        cleaned = sanitize_filename(new_title, fallback=item.title, max_len=120)
        item.title = cleaned
        item.filename = f"{cleaned}.{item.format}"
        saved = await self.repo.save(item)
        return to_media_response(saved)

    async def delete_item(self, file_id: str) -> None:
        item = await self.get_item(file_id)
        media_path = self.storage.library_file_path(item.stored_name)
        self.storage.remove_file(media_path)
        if item.thumbnail_name:
            self.storage.remove_file(self.storage.thumbnail_file_path(item.thumbnail_name))
        if item.subtitle_name:
            self.storage.remove_file(self.storage.subtitle_file_path(item.subtitle_name))
        await self.repo.delete(item)

    async def bulk_delete(self, ids: list[str]) -> int:
        deleted = 0
        for fid in ids:
            try:
                await self.delete_item(fid)
                deleted += 1
            except FluxaError:
                continue
        return deleted

    async def resolve_subtitle_file(self, file_id: str) -> Path:
        item = await self.get_item(file_id)
        if not item.subtitle_name:
            raise FluxaError("SUBTITLE_NOT_FOUND", "No subtitles saved for this item.", 404)
        path = self.storage.subtitle_file_path(item.subtitle_name)
        if not path.exists() or not path.is_file():
            raise FluxaError("SUBTITLE_NOT_FOUND", "Subtitle file is missing.", 404)
        return path

    async def resolve_media_file(self, file_id: str) -> tuple[MediaItem, Path]:
        item = await self.get_item(file_id)
        path = self.storage.library_file_path(item.stored_name)
        if not path.exists() or not path.is_file():
            raise FluxaError(
                code="FILE_MISSING",
                message="Stored media file is missing from disk.",
                status_code=404,
                recovery="Remove this entry or re-download the video.",
            )
        return item, path

    async def resolve_thumbnail_file(self, file_id: str) -> Path:
        item = await self.get_item(file_id)
        if not item.thumbnail_name:
            raise FluxaError(
                code="THUMBNAIL_NOT_FOUND",
                message="No thumbnail available for this item.",
                status_code=404,
            )
        path = self.storage.thumbnail_file_path(item.thumbnail_name)
        if not path.exists() or not path.is_file():
            raise FluxaError(
                code="THUMBNAIL_NOT_FOUND",
                message="Thumbnail file is missing.",
                status_code=404,
            )
        return path
