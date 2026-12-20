from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    client_ip,
    get_analyzer,
    get_app_settings,
    get_download_manager,
    get_storage,
    get_ws_manager,
    require_auth,
)
from app.core.config import Settings
from app.core.rate_limit import get_rate_limiter
from app.database.session import get_db_session
from app.schemas.common import BulkActionResponse
from app.schemas.downloads import (
    BatchDownloadRequest,
    BatchDownloadResponse,
    CreateDownloadRequest,
    DownloadCounts,
    DownloadJobResponse,
    DownloadListResponse,
    UpdatePriorityRequest,
)
from app.services.analyzer import UrlAnalyzerService
from app.services.download_service import DownloadService
from app.services.storage import StorageService
from app.services.ws_manager import WebSocketManager
from app.workers.download_manager import DownloadManager

router = APIRouter(prefix="/downloads", tags=["downloads"], dependencies=[Depends(require_auth)])


def _service(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    storage: StorageService = Depends(get_storage),
    ws_manager: WebSocketManager = Depends(get_ws_manager),
    manager: DownloadManager = Depends(get_download_manager),
    analyzer: UrlAnalyzerService = Depends(get_analyzer),
) -> DownloadService:
    return DownloadService(session, settings, storage, ws_manager, manager, analyzer)


@router.post("", response_model=DownloadJobResponse, status_code=status.HTTP_201_CREATED)
async def create_download(
    payload: CreateDownloadRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    service: DownloadService = Depends(_service),
) -> DownloadJobResponse:
    await get_rate_limiter().check(
        key=f"download:{client_ip(request)}",
        limit=settings.download_rate_limit_per_min,
        window_seconds=60,
    )
    job = await service.create_job(payload)
    return DownloadJobResponse.model_validate(job)


@router.get("", response_model=DownloadListResponse)
async def list_downloads(
    status_filter: str = Query(default="all", alias="status"),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    service: DownloadService = Depends(_service),
) -> DownloadListResponse:
    items, total, counts = await service.list_jobs(status_filter, search, limit, offset)
    return DownloadListResponse(
        items=[DownloadJobResponse.model_validate(j) for j in items],
        total=total,
        counts=DownloadCounts(**counts),
    )


@router.post("/batch", response_model=BatchDownloadResponse, status_code=status.HTTP_201_CREATED)
async def create_batch_downloads(
    payload: BatchDownloadRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    service: DownloadService = Depends(_service),
) -> BatchDownloadResponse:
    await get_rate_limiter().check(
        key=f"download:{client_ip(request)}",
        limit=settings.download_rate_limit_per_min,
        window_seconds=60,
    )
    return await service.batch_create_jobs(payload)


# Bulk endpoints registered BEFORE /{job_id}
@router.post("/bulk/pause-all", response_model=BulkActionResponse)
async def pause_all(service: DownloadService = Depends(_service)) -> BulkActionResponse:
    return await service.pause_all()


@router.post("/bulk/resume-all", response_model=BulkActionResponse)
async def resume_all(service: DownloadService = Depends(_service)) -> BulkActionResponse:
    return await service.resume_all()


@router.post("/bulk/retry-failed", response_model=BulkActionResponse)
async def retry_failed(service: DownloadService = Depends(_service)) -> BulkActionResponse:
    return await service.retry_failed()


@router.delete("/bulk/clear-queued", response_model=BulkActionResponse)
async def clear_queued(service: DownloadService = Depends(_service)) -> BulkActionResponse:
    return await service.clear_queued()


@router.get("/{job_id}", response_model=DownloadJobResponse)
async def get_download(job_id: str, service: DownloadService = Depends(_service)) -> DownloadJobResponse:
    job = await service.get_job(job_id)
    return DownloadJobResponse.model_validate(job)


@router.post("/{job_id}/pause", response_model=DownloadJobResponse)
async def pause_download(job_id: str, service: DownloadService = Depends(_service)) -> DownloadJobResponse:
    job = await service.pause_job(job_id)
    return DownloadJobResponse.model_validate(job)


@router.post("/{job_id}/resume", response_model=DownloadJobResponse)
async def resume_download(job_id: str, service: DownloadService = Depends(_service)) -> DownloadJobResponse:
    job = await service.resume_job(job_id)
    return DownloadJobResponse.model_validate(job)


@router.post("/{job_id}/retry", response_model=DownloadJobResponse)
async def retry_download(job_id: str, service: DownloadService = Depends(_service)) -> DownloadJobResponse:
    job = await service.retry_job(job_id)
    return DownloadJobResponse.model_validate(job)


@router.patch("/{job_id}/priority", response_model=DownloadJobResponse)
async def update_priority(
    job_id: str,
    payload: UpdatePriorityRequest,
    service: DownloadService = Depends(_service),
) -> DownloadJobResponse:
    job = await service.update_priority(job_id, payload.priority)
    return DownloadJobResponse.model_validate(job)


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_download(job_id: str, service: DownloadService = Depends(_service)) -> Response:
    await service.cancel_or_remove(job_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
