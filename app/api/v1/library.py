import re
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, Query, Response, status
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_storage, require_auth
from app.core.config import Settings
from app.core.errors import FluxaError
from app.core.security import sanitize_filename
from app.database.session import get_db_session
from app.schemas.common import BulkActionResponse
from app.schemas.library import (
    BulkDeleteLibraryRequest,
    LibraryListResponse,
    MediaItemResponse,
    RenameMediaRequest,
)
from app.services.library_service import LibraryService, to_media_response
from app.services.storage import StorageService

router = APIRouter(prefix="/library", tags=["library"], dependencies=[Depends(require_auth)])

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")
STREAM_CHUNK = 256 * 1024


def _service(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    storage: StorageService = Depends(get_storage),
) -> LibraryService:
    return LibraryService(session, settings, storage)


def _iter_file_range(path: Path, start: int, end: int) -> Iterator[bytes]:
    with open(path, "rb") as fh:
        fh.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            data = fh.read(min(STREAM_CHUNK, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


@router.get("", response_model=LibraryListResponse)
async def list_library(
    search: Optional[str] = Query(default=None),
    sort: str = Query(default="date", pattern="^(date|name|size)$"),
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    recent_only: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: LibraryService = Depends(_service),
) -> LibraryListResponse:
    return await service.list_items(
        search=search,
        sort=sort,
        order=order,
        recent_only=recent_only,
        limit=limit,
        offset=offset,
    )


@router.post("/bulk/delete", response_model=BulkActionResponse)
async def bulk_delete_library(
    payload: BulkDeleteLibraryRequest,
    service: LibraryService = Depends(_service),
) -> BulkActionResponse:
    deleted = await service.bulk_delete(payload.ids)
    return BulkActionResponse(affected_count=deleted, message=f"Deleted {deleted} file(s).")


@router.get("/{file_id}", response_model=MediaItemResponse)
async def get_library_item(file_id: str, service: LibraryService = Depends(_service)) -> MediaItemResponse:
    item = await service.get_item(file_id)
    return to_media_response(item)


@router.patch("/{file_id}", response_model=MediaItemResponse)
async def rename_library_item(
    file_id: str,
    payload: RenameMediaRequest,
    service: LibraryService = Depends(_service),
) -> MediaItemResponse:
    return await service.rename_item(file_id, payload.title)


@router.delete("/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_library_item(file_id: str, service: LibraryService = Depends(_service)) -> Response:
    await service.delete_item(file_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _content_disposition_header(disposition: str, filename: str, fallback_ext: str) -> str:
    """RFC 5987/6266 safe Content-Disposition header supporting Unicode/emoji filenames."""
    clean_ext = fallback_ext.lstrip(".").lower() or "mp4"
    ascii_stem = Path(filename).stem.encode("ascii", "ignore").decode("ascii")
    ascii_stem = re.sub(r'[^A-Za-z0-9._ -]+', "_", ascii_stem).strip(" ._-")
    ascii_name = f"{ascii_stem}.{clean_ext}" if ascii_stem else f"fluxa_media.{clean_ext}"
    utf8_name = quote(filename.replace('"', "").replace("\r", "").replace("\n", ""), safe="")
    return f'{disposition}; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}'


@router.get("/{file_id}/stream")
async def stream_library_item(
    file_id: str,
    download: bool = Query(default=False),
    range_header: Optional[str] = Header(default=None, alias="Range"),
    service: LibraryService = Depends(_service),
):
    item, path = await service.resolve_media_file(file_id)
    file_size = path.stat().st_size
    safe_dl_name = sanitize_filename(item.filename, fallback=f"video.{item.format}", max_len=120)

    disposition = "attachment" if download else "inline"
    common_headers = {
        "Accept-Ranges": "bytes",
        "X-Content-Type-Options": "nosniff",
        "Content-Disposition": _content_disposition_header(disposition, safe_dl_name, item.format),
    }

    if range_header and file_size > 0:
        match = RANGE_RE.fullmatch(range_header.strip())
        if not match:
            raise FluxaError("INVALID_RANGE", "Malformed Range header.", 416)
        start_str, end_str = match.groups()
        if start_str == "" and end_str == "":
            raise FluxaError("INVALID_RANGE", "Empty byte range.", 416)

        if start_str == "":
            suffix = int(end_str)
            start = max(0, file_size - suffix)
            end = file_size - 1
        else:
            start = int(start_str)
            end = int(end_str) if end_str else file_size - 1
            end = min(end, file_size - 1)

        if start >= file_size or start > end:
            return Response(
                status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
                headers={"Content-Range": f"bytes */{file_size}"},
            )

        content_length = end - start + 1
        headers = {
            **common_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
        }
        return StreamingResponse(
            _iter_file_range(path, start, end),
            status_code=status.HTTP_206_PARTIAL_CONTENT,
            media_type=item.mime_type or "video/mp4",
            headers=headers,
        )

    return FileResponse(
        path=path,
        media_type=item.mime_type or "video/mp4",
        headers=common_headers,
    )


@router.get("/{file_id}/thumbnail")
async def get_library_thumbnail(file_id: str, service: LibraryService = Depends(_service)):
    thumb_path = await service.resolve_thumbnail_file(file_id)
    return FileResponse(
        path=thumb_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/{file_id}/subtitles")
async def get_library_subtitles(file_id: str, service: LibraryService = Depends(_service)):
    sub_path = await service.resolve_subtitle_file(file_id)
    media = "text/vtt; charset=utf-8" if sub_path.suffix.lower() == ".vtt" else "text/plain; charset=utf-8"
    return FileResponse(
        path=sub_path,
        media_type=media,
        headers={"Cache-Control": "public, max-age=86400"},
    )
