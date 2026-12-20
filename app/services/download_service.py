import uuid
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import FluxaError
from app.core.security import sanitize_filename, validate_remote_url
from app.models.download_job import DownloadJob
from app.repositories.download_repo import DownloadRepository
from app.repositories.settings_repo import SettingsRepository
from app.schemas.common import BulkActionResponse
from app.schemas.downloads import (
    BatchDownloadFailure,
    BatchDownloadRequest,
    BatchDownloadResponse,
    CreateDownloadRequest,
    DownloadJobResponse,
)
from app.services.analyzer import UrlAnalyzerService
from app.services.storage import StorageService
from app.services.ws_manager import WebSocketManager
from app.utils.formatting import format_download_filename
from app.utils.url_tokens import verify_download_token
from app.workers.download_manager import DownloadManager


def _serialize(job: DownloadJob) -> dict:
    return DownloadJobResponse.model_validate(job).model_dump(mode="json")


class DownloadService:
    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        storage: StorageService,
        ws_manager: WebSocketManager,
        manager: DownloadManager,
        analyzer: UrlAnalyzerService,
    ) -> None:
        self.session = session
        self.settings = settings
        self.storage = storage
        self.ws_manager = ws_manager
        self.manager = manager
        self.analyzer = analyzer
        self.repo = DownloadRepository(session)
        self.settings_repo = SettingsRepository(session)

    async def create_job(self, req: CreateDownloadRequest) -> DownloadJob:
        token_data = (
            verify_download_token(req.download_token, self.settings.token_secret)
            if req.download_token
            else None
        )

        if token_data is not None:
            source_url = await validate_remote_url(str(token_data["source_url"]), self.settings)
            stream_url = await validate_remote_url(str(token_data["stream_url"]), self.settings)
            platform_id = str(token_data["platform_id"])
            platform_name = str(token_data["platform_name"])
            title = str(token_data["title"])
            quality_id = str(token_data["quality_id"])
            quality_label = str(token_data["quality_label"])
            fmt = str(token_data["format"])
            mime_type = token_data.get("mime_type")
            total_bytes = token_data.get("file_size_bytes")
            accept_ranges = bool(token_data.get("accept_ranges"))
            etag = token_data.get("etag")
            thumbnail_url = token_data.get("thumbnail_url")
            engine = str(token_data.get("engine") or ("direct" if platform_id in ("direct_mp4", "direct_webm") else "ytdlp"))
            format_selector = token_data.get("format_selector")
            media_kind = str(token_data.get("media_kind") or "video")
            audio_bitrate = str(token_data["audio_bitrate"]) if token_data.get("audio_bitrate") else None
        else:
            analysis = await self.analyzer.analyze(req.url, self.settings)
            if not analysis.downloadable or not analysis.qualities:
                raise FluxaError(
                    code="NOT_DOWNLOADABLE",
                    message=analysis.availability_message,
                    status_code=422,
                    recovery=analysis.recovery_hint or "Choose a verified video URL.",
                )
            selected = next(
                (q for q in analysis.qualities if q.id == req.quality_id),
                analysis.qualities[0],
            )
            verified = (
                verify_download_token(selected.download_token, self.settings.token_secret)
                if selected.download_token
                else None
            )
            source_url = analysis.normalized_url
            stream_url = str(verified["stream_url"]) if verified else analysis.normalized_url
            platform_id = analysis.platform.id
            platform_name = analysis.platform.name
            title = analysis.title
            quality_id = selected.id
            quality_label = selected.label
            fmt = selected.format
            mime_type = selected.mime_type
            total_bytes = selected.file_size_bytes
            accept_ranges = analysis.accept_ranges
            etag = verified.get("etag") if verified else None
            thumbnail_url = analysis.thumbnail_url
            engine = str(
                verified.get("engine")
                if verified and verified.get("engine")
                else ("ytdlp" if analysis.platform.integration_type == "ytdlp" else "direct")
            )
            format_selector = verified.get("format_selector") if verified else None
            media_kind = str(verified.get("media_kind") if verified else selected.kind)
            audio_bitrate = (
                str(verified["audio_bitrate"]) if verified and verified.get("audio_bitrate") else None
            )

        if isinstance(total_bytes, int) and total_bytes > self.settings.max_file_size_bytes:
            raise FluxaError(
                code="FILE_TOO_LARGE",
                message=f"File exceeds the server limit of {self.settings.max_file_size_mb} MB.",
                status_code=413,
                recovery="Select a smaller quality option or raise MAX_FILE_SIZE_MB.",
            )

        app_cfg = await self.settings_repo.get_or_create()
        raw_title = sanitize_filename(req.custom_filename, fallback=title) if req.custom_filename else title
        filename = format_download_filename(
            template=app_cfg.filename_format,
            title=raw_title,
            platform_id=platform_id,
            quality_label=quality_label,
            ext=fmt,
            now=datetime.now(timezone.utc),
        )
        subtitle_lang = (
            req.subtitle_lang.strip()[:24]
            if req.subtitle_lang and media_kind == "video" and engine == "ytdlp"
            else None
        )

        job_id = str(uuid.uuid4())
        job = DownloadJob(
            id=job_id,
            source_url=source_url,
            platform_id=platform_id,
            platform_name=platform_name,
            title=raw_title[:255],
            filename=filename[:255],
            thumbnail_url=str(thumbnail_url) if thumbnail_url else None,
            quality_id=quality_id,
            quality_label=quality_label,
            media_kind="audio" if media_kind == "audio" else "video",
            format=fmt,
            mime_type=str(mime_type) if mime_type else f"{'audio' if media_kind == 'audio' else 'video'}/{fmt}",
            engine=engine,
            stream_url=stream_url,
            format_selector=str(format_selector) if format_selector else None,
            audio_bitrate=audio_bitrate,
            subtitle_lang=subtitle_lang,
            status="queued",
            progress_percent=0.0,
            bytes_downloaded=0,
            total_bytes=int(total_bytes) if isinstance(total_bytes, int) else None,
            speed_bytes_per_sec=0.0,
            accept_ranges=accept_ranges,
            etag=str(etag) if etag else None,
            priority=req.priority,
        )
        created = await self.repo.create(job)
        self.manager.register_job_spec(
            created.id,
            stream_url=stream_url,
            engine=engine,
            format_selector=str(format_selector) if format_selector else None,
        )
        await self.ws_manager.broadcast("job.created", _serialize(created))
        self.manager.wake()
        return created

    async def batch_create_jobs(self, req: BatchDownloadRequest) -> BatchDownloadResponse:
        created: List[DownloadJobResponse] = []
        failed: List[BatchDownloadFailure] = []
        seen: set[str] = set()
        for raw_url in req.urls:
            u = raw_url.strip()
            if not u or u in seen:
                continue
            seen.add(u)
            try:
                job = await self.create_job(
                    CreateDownloadRequest(
                        url=u,
                        quality_id=req.quality_id,
                        priority=req.priority,
                    )
                )
                created.append(DownloadJobResponse.model_validate(job))
            except FluxaError as exc:
                failed.append(BatchDownloadFailure(url=u, error=exc.message))
            except Exception as exc:
                failed.append(BatchDownloadFailure(url=u, error=str(exc) or "Could not queue URL."))
        return BatchDownloadResponse(created=created, failed=failed)

    async def list_jobs(
        self,
        status: str = "all",
        search: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[DownloadJob], int, Dict[str, int]]:
        items, total = await self.repo.list_jobs(status, search, limit, offset)
        counts = await self.repo.counts()
        return items, total, counts

    async def get_job(self, job_id: str) -> DownloadJob:
        job = await self.repo.get(job_id)
        if job is None:
            raise FluxaError(
                code="JOB_NOT_FOUND",
                message="Download job was not found.",
                status_code=404,
                recovery="Refresh your download list to see current jobs.",
            )
        return job

    async def pause_job(self, job_id: str) -> DownloadJob:
        job = await self.get_job(job_id)
        if job.status == "paused":
            return job
        if job.status == "downloading":
            await self.manager.request_pause(job_id)
            self.session.expire_all()
            refreshed = await self.repo.get(job_id)
            if refreshed is None:
                raise FluxaError("JOB_NOT_FOUND", "Job no longer exists.", 404)
            return refreshed
        if job.status == "queued":
            job.status = "paused"
            job.speed_bytes_per_sec = 0.0
            job.eta_seconds = None
            saved = await self.repo.save(job)
            await self.ws_manager.broadcast("job.updated", _serialize(saved))
            return saved
        raise FluxaError(
            code="INVALID_STATE",
            message=f"Cannot pause a job in '{job.status}' state.",
            status_code=409,
        )

    async def resume_job(self, job_id: str) -> DownloadJob:
        job = await self.get_job(job_id)
        if job.status != "paused":
            raise FluxaError(
                code="INVALID_STATE",
                message=f"Only paused jobs can be resumed (current state: '{job.status}').",
                status_code=409,
            )
        job.status = "queued"
        job.error_code = None
        job.error_message = None
        job.recovery_hint = None
        saved = await self.repo.save(job)
        await self.ws_manager.broadcast("job.updated", _serialize(saved))
        self.manager.wake()
        return saved

    async def retry_job(self, job_id: str) -> DownloadJob:
        job = await self.get_job(job_id)
        if job.status not in ("failed", "cancelled"):
            raise FluxaError(
                code="INVALID_STATE",
                message="Only failed or cancelled jobs can be retried.",
                status_code=409,
            )
        part = self.storage.part_file_path(job.id)
        if not job.accept_ranges:
            self.storage.remove_job_temp_files(job.id)
            job.bytes_downloaded = 0
            job.progress_percent = 0.0
        elif part.exists():
            job.bytes_downloaded = part.stat().st_size
        else:
            temp_bytes = self.storage.job_temp_bytes(job.id)
            if temp_bytes > 0:
                job.bytes_downloaded = temp_bytes
        job.status = "queued"
        job.retry_count += 1
        job.error_code = None
        job.error_message = None
        job.recovery_hint = None
        job.speed_bytes_per_sec = 0.0
        job.eta_seconds = None
        job.completed_at = None
        saved = await self.repo.save(job)
        await self.ws_manager.broadcast("job.updated", _serialize(saved))
        self.manager.wake()
        return saved

    async def update_priority(self, job_id: str, priority: int) -> DownloadJob:
        job = await self.get_job(job_id)
        job.priority = max(0, min(100, priority))
        saved = await self.repo.save(job)
        await self.ws_manager.broadcast("job.updated", _serialize(saved))
        self.manager.wake()
        return saved

    async def cancel_or_remove(self, job_id: str) -> str:
        job = await self.get_job(job_id)
        if job.status == "downloading":
            await self.manager.request_cancel(job_id)
            return "cancelled"
        if job.status == "queued":
            self.storage.remove_job_temp_files(job.id)
            job.status = "cancelled"
            job.speed_bytes_per_sec = 0.0
            job.eta_seconds = None
            job.completed_at = datetime.now(timezone.utc)
            saved = await self.repo.save(job)
            await self.manager._record_history(saved)
            await self.ws_manager.broadcast("job.cancelled", _serialize(saved))
            return "cancelled"

        # Paused, completed, failed, cancelled -> delete job record & any leftover temp files
        self.storage.remove_job_temp_files(job.id)
        await self.repo.delete(job)
        await self.ws_manager.broadcast("job.removed", {"id": job_id})
        return "removed"

    async def pause_all(self) -> BulkActionResponse:
        jobs = await self.repo.list_by_statuses(("downloading", "queued"))
        affected = 0
        for job in jobs:
            try:
                await self.pause_job(job.id)
                affected += 1
            except FluxaError:
                continue
        await self.ws_manager.broadcast("queue.updated", {"action": "pause_all", "affected": affected})
        return BulkActionResponse(affected_count=affected, message=f"Paused {affected} job(s).")

    async def resume_all(self) -> BulkActionResponse:
        jobs = await self.repo.list_by_statuses(("paused",))
        affected = 0
        for job in jobs:
            job.status = "queued"
            job.error_code = None
            job.error_message = None
            affected += 1
        await self.session.commit()
        await self.ws_manager.broadcast("queue.updated", {"action": "resume_all", "affected": affected})
        self.manager.wake()
        return BulkActionResponse(affected_count=affected, message=f"Resumed {affected} job(s).")

    async def retry_failed(self) -> BulkActionResponse:
        jobs = await self.repo.list_by_statuses(("failed",))
        affected = 0
        for job in jobs:
            if not job.accept_ranges:
                self.storage.remove_file(self.storage.part_file_path(job.id))
                job.bytes_downloaded = 0
                job.progress_percent = 0.0
            job.status = "queued"
            job.retry_count += 1
            job.error_code = None
            job.error_message = None
            job.recovery_hint = None
            job.completed_at = None
            affected += 1
        await self.session.commit()
        await self.ws_manager.broadcast("queue.updated", {"action": "retry_failed", "affected": affected})
        self.manager.wake()
        return BulkActionResponse(affected_count=affected, message=f"Re-queued {affected} failed job(s).")

    async def clear_queued(self) -> BulkActionResponse:
        jobs = await self.repo.list_by_statuses(("queued", "paused"))
        affected = 0
        for job in jobs:
            self.storage.remove_job_temp_files(job.id)
            await self.session.delete(job)
            affected += 1
        await self.session.commit()
        await self.ws_manager.broadcast("queue.updated", {"action": "clear_queued", "affected": affected})
        return BulkActionResponse(affected_count=affected, message=f"Removed {affected} queued job(s).")
