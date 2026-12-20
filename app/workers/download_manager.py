import asyncio
import logging
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Set
from urllib.parse import urljoin

import httpx
from sqlalchemy import select

from app.core.config import Settings
from app.core.errors import FluxaError
from app.core.security import validate_remote_url
from app.database.session import get_session_maker
from app.models.app_settings import AppSettings
from app.models.download_job import DownloadJob
from app.models.history_entry import DownloadHistory
from app.models.media_item import MediaItem
from app.schemas.downloads import DownloadJobResponse
from app.services.media_probe import (
    ensure_browser_playable_mp4,
    generate_thumbnail,
    probe_media_file,
)
from app.services.platforms.direct import REDIRECT_STATUSES
from app.services.platforms.ytdlp_provider import (
    _cookiefile_if_valid,
    format_selector_for_quality,
    friendly_ytdlp_error,
    yt_dlp_available,
)
from app.services.storage import StorageService
from app.services.ws_manager import WebSocketManager

logger = logging.getLogger(__name__)


class _JobPausedSignal(Exception):
    pass


class _JobCancelledSignal(Exception):
    pass


def _serialize_job(job: DownloadJob) -> dict:
    return DownloadJobResponse.model_validate(job).model_dump(mode="json")


class DownloadManager:
    """Async priority download worker pool with real HTTP Range pause/resume & WS broadcasts."""

    def __init__(
        self,
        settings: Settings,
        storage: StorageService,
        ws_manager: WebSocketManager,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.ws_manager = ws_manager

        self._max_concurrency: int = 3
        self._auto_retry: bool = True
        self._max_retries: int = 2

        self._active_tasks: Dict[str, asyncio.Task] = {}
        self._pause_flags: Set[str] = set()
        self._cancel_flags: Set[str] = set()
        self._stream_urls: Dict[str, str] = {}
        self._job_specs: Dict[str, Dict[str, Any]] = {}

        self._wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._scheduler_task: Optional[asyncio.Task] = None
        self._cleanup_task: Optional[asyncio.Task] = None

    @property
    def active_count(self) -> int:
        return len(self._active_tasks)

    def apply_runtime_settings(
        self,
        max_concurrent_downloads: int,
        auto_retry: bool,
        max_retries: int,
    ) -> None:
        self._max_concurrency = max(1, min(8, int(max_concurrent_downloads)))
        self._auto_retry = bool(auto_retry)
        self._max_retries = max(0, min(5, int(max_retries)))
        self.wake()

    def register_stream_url(self, job_id: str, stream_url: str) -> None:
        self._stream_urls[job_id] = stream_url

    def register_job_spec(
        self,
        job_id: str,
        stream_url: str,
        engine: str = "direct",
        format_selector: Optional[str] = None,
    ) -> None:
        self._stream_urls[job_id] = stream_url
        self._job_specs[job_id] = {
            "engine": engine,
            "format_selector": format_selector,
        }

    def wake(self) -> None:
        self._wake_event.set()

    async def start(self) -> None:
        self._stop_event.clear()
        await self._recover_interrupted_jobs()
        self._scheduler_task = asyncio.create_task(self._scheduler_loop(), name="fluxa-scheduler")
        self._cleanup_task = asyncio.create_task(self._cleanup_loop(), name="fluxa-cleanup")
        self.wake()

    async def stop(self) -> None:
        self._stop_event.set()
        self.wake()
        for attr in ("_scheduler_task", "_cleanup_task"):
            t = getattr(self, attr)
            if t is not None:
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
                setattr(self, attr, None)

        tasks = list(self._active_tasks.items())
        for job_id, task in tasks:
            self._pause_flags.add(job_id)
            task.cancel()
        if tasks:
            await asyncio.gather(*(t for _, t in tasks), return_exceptions=True)
        self._active_tasks.clear()

    async def _cleanup_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                session_maker = get_session_maker()
                async with session_maker() as session:
                    rows = (
                        await session.execute(
                            select(DownloadJob.id).where(
                                DownloadJob.status.in_(("downloading", "queued", "paused"))
                            )
                        )
                    ).scalars().all()
                    active_ids = set(rows)
                removed = self.storage.cleanup_orphaned_temp_files(
                    active_ids, ttl_hours=self.settings.temp_cleanup_ttl_hours
                )
                if removed:
                    logger.info("Cleaned %d orphaned temp file(s)", removed)
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Temp cleanup sweep failed")
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=1800.0)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

    async def _recover_interrupted_jobs(self) -> None:
        session_maker = get_session_maker()
        async with session_maker() as session:
            app_cfg = await session.get(AppSettings, 1)
            if app_cfg is not None:
                self._max_concurrency = max(1, min(8, app_cfg.max_concurrent_downloads))
                self._auto_retry = app_cfg.auto_retry
                self._max_retries = app_cfg.max_retries

            rows = (
                await session.execute(
                    select(DownloadJob).where(DownloadJob.status == "downloading")
                )
            ).scalars().all()
            for job in rows:
                part = self.storage.part_file_path(job.id)
                if job.accept_ranges and part.exists() and part.stat().st_size > 0:
                    job.status = "paused"
                    job.bytes_downloaded = part.stat().st_size
                else:
                    job.status = "queued"
                job.speed_bytes_per_sec = 0.0
                job.eta_seconds = None
            await session.commit()

    async def request_pause(self, job_id: str) -> None:
        self._pause_flags.add(job_id)
        task = self._active_tasks.get(job_id)
        if task and not task.done():
            # For yt-dlp thread downloads, progress hook raises _JobPausedSignal promptly.
            # Only force-cancel direct asyncio HTTPX tasks immediately.
            spec = self._job_specs.get(job_id) or {}
            if spec.get("engine") != "ytdlp":
                task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=10.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    async def request_cancel(self, job_id: str) -> None:
        self._cancel_flags.add(job_id)
        task = self._active_tasks.get(job_id)
        if task and not task.done():
            spec = self._job_specs.get(job_id) or {}
            if spec.get("engine") != "ytdlp":
                task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=10.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    async def _scheduler_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self._dispatch_available()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.exception("Download scheduler iteration failed")

            self._wake_event.clear()
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=1.5)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

    async def _dispatch_available(self) -> None:
        # Prune finished tasks
        for job_id in [jid for jid, t in self._active_tasks.items() if t.done()]:
            self._active_tasks.pop(job_id, None)

        free_slots = self._max_concurrency - len(self._active_tasks)
        if free_slots <= 0:
            return

        session_maker = get_session_maker()
        async with session_maker() as session:
            stmt = (
                select(DownloadJob)
                .where(DownloadJob.status == "queued")
                .order_by(DownloadJob.priority.desc(), DownloadJob.created_at.asc())
                .limit(free_slots)
            )
            queued = list((await session.execute(stmt)).scalars().all())
            to_start: list[str] = []
            for job in queued:
                if job.id in self._active_tasks:
                    continue
                self._pause_flags.discard(job.id)
                self._cancel_flags.discard(job.id)
                job.status = "downloading"
                job.error_code = None
                job.error_message = None
                job.recovery_hint = None
                if job.started_at is None:
                    job.started_at = datetime.now(timezone.utc)
                to_start.append(job.id)

            if to_start:
                await session.commit()
                for job in queued:
                    if job.id in to_start:
                        await self.ws_manager.broadcast("job.updated", _serialize_job(job))

        for job_id in to_start:
            task = asyncio.create_task(self._run_job(job_id), name=f"fluxa-dl-{job_id[:8]}")
            self._active_tasks[job_id] = task

    async def _record_history(self, job: DownloadJob) -> None:
        session_maker = get_session_maker()
        async with session_maker() as session:
            entry = DownloadHistory(
                id=str(uuid.uuid4()),
                job_id=job.id,
                title=job.title,
                filename=job.filename,
                source_url=job.source_url,
                platform_id=job.platform_id,
                platform_name=job.platform_name,
                status=job.status,
                file_size_bytes=job.bytes_downloaded,
                quality_label=job.quality_label,
                format=job.format,
                error_message=job.error_message,
                created_at=job.created_at,
                completed_at=job.completed_at or datetime.now(timezone.utc),
            )
            session.add(entry)
            await session.commit()

    async def _finalize_paused(self, job_id: str, bytes_written: int, total_bytes: Optional[int], accept_ranges: bool) -> None:
        part_path = self.storage.part_file_path(job_id)
        if not accept_ranges:
            self.storage.remove_file(part_path)
            bytes_written = 0

        session_maker = get_session_maker()
        async with session_maker() as session:
            job = await session.get(DownloadJob, job_id)
            if job is None:
                return
            job.status = "paused"
            job.bytes_downloaded = bytes_written
            job.total_bytes = total_bytes
            job.progress_percent = (
                round(min(100.0, (bytes_written / total_bytes) * 100.0), 2)
                if total_bytes and total_bytes > 0
                else 0.0
            )
            job.speed_bytes_per_sec = 0.0
            job.eta_seconds = None
            await session.commit()
            await session.refresh(job)
            await self.ws_manager.broadcast("job.updated", _serialize_job(job))

    async def _finalize_cancelled(self, job_id: str) -> None:
        self.storage.remove_job_temp_files(job_id)
        self._stream_urls.pop(job_id, None)
        self._job_specs.pop(job_id, None)

        session_maker = get_session_maker()
        async with session_maker() as session:
            job = await session.get(DownloadJob, job_id)
            if job is None:
                return
            job.status = "cancelled"
            job.speed_bytes_per_sec = 0.0
            job.eta_seconds = None
            job.completed_at = datetime.now(timezone.utc)
            await session.commit()
            await session.refresh(job)
            payload = _serialize_job(job)
        await self._record_history(job)
        await self.ws_manager.broadcast("job.cancelled", payload)

    async def _finalize_failed(
        self,
        job_id: str,
        code: str,
        message: str,
        recovery: Optional[str],
        retryable: bool = False,
    ) -> None:
        session_maker = get_session_maker()
        async with session_maker() as session:
            job = await session.get(DownloadJob, job_id)
            if job is None:
                return

            if retryable and self._auto_retry and job.retry_count < self._max_retries:
                job.retry_count += 1
                job.status = "queued"
                job.speed_bytes_per_sec = 0.0
                job.eta_seconds = None
                job.error_code = code
                job.error_message = f"{message} (retrying {job.retry_count}/{self._max_retries})"
                job.recovery_hint = recovery
                await session.commit()
                await session.refresh(job)
                await self.ws_manager.broadcast("job.updated", _serialize_job(job))
                delay = min(1.5 * (2 ** (job.retry_count - 1)), 8.0)
                asyncio.create_task(self._delayed_wake(delay))
                return

            if not job.accept_ranges:
                self.storage.remove_file(self.storage.part_file_path(job_id))
            job.status = "failed"
            job.error_code = code
            job.error_message = message
            job.recovery_hint = recovery
            job.speed_bytes_per_sec = 0.0
            job.eta_seconds = None
            job.completed_at = datetime.now(timezone.utc)
            await session.commit()
            await session.refresh(job)
            payload = _serialize_job(job)
            final_job = job

        await self._record_history(final_job)
        await self.ws_manager.broadcast("job.failed", payload)

    async def _delayed_wake(self, delay: float) -> None:
        await asyncio.sleep(delay)
        self.wake()

    async def _run_ytdlp_job(
        self,
        job_id: str,
        source_url: str,
        quality_id: str,
        format_selector: Optional[str],
        media_kind: str = "video",
        target_format: str = "mp4",
        audio_bitrate: Optional[str] = None,
        subtitle_lang: Optional[str] = None,
    ) -> None:
        if not yt_dlp_available():
            await self._finalize_failed(
                job_id,
                code="YTDLP_MISSING",
                message="yt-dlp is not installed on the backend server.",
                recovery="Run 'pip install yt-dlp' in the backend environment and restart.",
                retryable=False,
            )
            return

        loop = asyncio.get_running_loop()
        started_monotonic = time.monotonic()
        last_broadcast = {"ts": 0.0}
        last_bytes = {"downloaded": 0, "total": None}
        selector = format_selector or format_selector_for_quality(quality_id)
        ffmpeg_bin = shutil.which("ffmpeg")
        outtmpl = str(self.settings.tmp_path / f"{job_id}.%(ext)s")

        async def _emit_progress(
            downloaded: int,
            total: Optional[int],
            speed: float,
            eta: Optional[float],
        ) -> None:
            pct = (
                round(min(99.5, (downloaded / total) * 100.0), 2)
                if total and total > 0
                else 0.0
            )
            session_maker = get_session_maker()
            async with session_maker() as session:
                j = await session.get(DownloadJob, job_id)
                if j is None:
                    return
                j.bytes_downloaded = downloaded
                if total and total > 0:
                    j.total_bytes = total
                j.progress_percent = pct
                j.speed_bytes_per_sec = round(speed, 1) if speed > 0 else 0.0
                j.eta_seconds = round(eta, 1) if eta is not None and eta >= 0 else None
                await session.commit()
                await session.refresh(j)
                await self.ws_manager.broadcast("job.progress", _serialize_job(j))

        def _sync_download() -> None:
            import yt_dlp

            def _progress_hook(d: dict) -> None:
                if job_id in self._cancel_flags:
                    raise _JobCancelledSignal()
                if job_id in self._pause_flags:
                    raise _JobPausedSignal()

                status = d.get("status")
                if status == "downloading":
                    downloaded = int(d.get("downloaded_bytes") or 0)
                    total_raw = d.get("total_bytes") or d.get("total_bytes_estimate")
                    total = int(total_raw) if isinstance(total_raw, (int, float)) and total_raw > 0 else None
                    speed_raw = d.get("speed")
                    speed = float(speed_raw) if isinstance(speed_raw, (int, float)) and speed_raw > 0 else 0.0
                    eta_raw = d.get("eta")
                    eta = float(eta_raw) if isinstance(eta_raw, (int, float)) and eta_raw >= 0 else None

                    last_bytes["downloaded"] = downloaded
                    last_bytes["total"] = total

                    if downloaded > self.settings.max_file_size_bytes:
                        raise FluxaError(
                            code="FILE_TOO_LARGE",
                            message=f"Download exceeded the {self.settings.max_file_size_mb} MB file limit.",
                            status_code=413,
                            recovery="Select a lower resolution or raise MAX_FILE_SIZE_MB.",
                        )

                    now = time.monotonic()
                    if now - last_broadcast["ts"] >= 0.3:
                        last_broadcast["ts"] = now
                        fut = asyncio.run_coroutine_threadsafe(
                            _emit_progress(downloaded, total, speed, eta),
                            loop,
                        )
                        try:
                            fut.result(timeout=2.0)
                        except Exception:
                            pass
                elif status == "finished":
                    downloaded = int(d.get("downloaded_bytes") or d.get("total_bytes") or last_bytes["downloaded"])
                    total = int(d.get("total_bytes") or downloaded) if downloaded else last_bytes["total"]
                    last_bytes["downloaded"] = downloaded
                    last_bytes["total"] = total
                    fut = asyncio.run_coroutine_threadsafe(
                        _emit_progress(downloaded, total, 0.0, 0.0),
                        loop,
                    )
                    try:
                        fut.result(timeout=2.0)
                    except Exception:
                        pass

            opts: Dict[str, Any] = {
                "format": selector,
                "outtmpl": outtmpl,
                "noplaylist": True,
                "continuedl": True,
                "nopart": False,
                "retries": 3,
                "fragment_retries": 3,
                "socket_timeout": max(10.0, min(self.settings.request_timeout_seconds, 30.0)),
                "allow_unplayable_formats": False,
                "quiet": True,
                "no_warnings": True,
                "progress_hooks": [_progress_hook],
            }
            if ffmpeg_bin:
                opts["ffmpeg_location"] = ffmpeg_bin
                if media_kind == "audio":
                    preferred_codec = "m4a" if target_format == "m4a" else "mp3"
                    pp: Dict[str, Any] = {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": preferred_codec,
                    }
                    if audio_bitrate and preferred_codec == "mp3":
                        pp["preferredquality"] = audio_bitrate
                    opts["postprocessors"] = [pp]
                else:
                    opts["merge_output_format"] = "mp4"
                    opts["format_sort"] = ["vcodec:h264", "acodec:m4a", "ext:mp4:m4a"]
                    opts["postprocessor_args"] = {"merger": ["-movflags", "+faststart"]}

            if subtitle_lang and media_kind == "video":
                opts["writesubtitles"] = True
                opts["writeautomaticsub"] = True
                opts["subtitleslangs"] = [subtitle_lang]
                opts["subtitlesformat"] = "vtt"

            cookiefile = _cookiefile_if_valid(self.settings)
            if cookiefile:
                opts["cookiefile"] = cookiefile

            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([source_url])

        try:
            await validate_remote_url(source_url, self.settings)
            await loop.run_in_executor(None, _sync_download)

            if job_id in self._cancel_flags:
                await self._finalize_cancelled(job_id)
                return
            if job_id in self._pause_flags:
                await self._finalize_paused(
                    job_id,
                    self.storage.job_temp_bytes(job_id) or last_bytes["downloaded"],
                    last_bytes["total"],
                    True,
                )
                return

            output_path = self.storage.find_ytdlp_output_file(job_id)
            if output_path is None or not output_path.exists():
                await self._finalize_failed(
                    job_id,
                    code="OUTPUT_MISSING",
                    message="Download finished but the output media file could not be located.",
                    recovery="Ensure ffmpeg is available and retry the download.",
                    retryable=False,
                )
                return

            final_size = output_path.stat().st_size
            if final_size > self.settings.max_file_size_bytes:
                self.storage.remove_job_temp_files(job_id)
                await self._finalize_failed(
                    job_id,
                    code="FILE_TOO_LARGE",
                    message=f"File exceeds the {self.settings.max_file_size_mb} MB server limit.",
                    recovery="Choose a lower resolution and retry.",
                    retryable=False,
                )
                return

            if self.storage.total_managed_bytes() > self.settings.storage_limit_bytes:
                self.storage.remove_job_temp_files(job_id)
                await self._finalize_failed(
                    job_id,
                    code="INSUFFICIENT_STORAGE",
                    message="Managed storage limit exceeded.",
                    recovery="Delete unused videos from Library and retry.",
                    retryable=False,
                )
                return

            ext = output_path.suffix.lstrip(".").lower()
            allowed_exts = ("mp4", "webm", "m4v", "mov", "mkv", "mp3", "m4a")
            clean_ext = ext if ext in allowed_exts else ("mp3" if media_kind == "audio" else "mp4")
            mime_map = {
                "webm": "video/webm",
                "mp3": "audio/mpeg",
                "m4a": "audio/mp4",
            }
            mime_type = mime_map.get(clean_ext, "video/mp4")
            is_audio = clean_ext in ("mp3", "m4a") or media_kind == "audio"

            library_id = str(uuid.uuid4())
            stored_name = f"{library_id}.{clean_ext}"

            # Check for downloaded subtitle file before cleaning temp dir
            sub_source = self.storage.find_ytdlp_subtitle_file(job_id) if subtitle_lang else None
            subtitle_name: Optional[str] = None
            if sub_source is not None and sub_source.exists():
                sub_ext = sub_source.suffix.lstrip(".").lower()
                if sub_ext not in ("vtt", "srt"):
                    sub_ext = "vtt"
                subtitle_name = f"{library_id}.{sub_ext}"
                shutil.move(str(sub_source), str(self.storage.subtitle_file_path(subtitle_name)))

            final_path = self.storage.move_to_library(output_path, stored_name)
            self.storage.remove_job_temp_files(job_id)

            probe = await probe_media_file(final_path)
            if not is_audio:
                converted_path = await ensure_browser_playable_mp4(final_path, probe)
                if converted_path != final_path:
                    final_path = converted_path
                    stored_name = final_path.name
                    clean_ext = "mp4"
                    mime_type = "video/mp4"
                    final_size = final_path.stat().st_size
                    probe = await probe_media_file(final_path)
            thumb_name = f"{library_id}.jpg"
            thumb_path = self.storage.thumbnail_file_path(thumb_name)
            thumb_ok = (
                False
                if is_audio
                else await generate_thumbnail(final_path, thumb_path, probe.duration_seconds)
            )

            elapsed = max(0.05, time.monotonic() - started_monotonic)
            avg_speed = round(final_size / elapsed, 1)

            session_maker = get_session_maker()
            async with session_maker() as session:
                job = await session.get(DownloadJob, job_id)
                if job is None:
                    self.storage.remove_file(final_path)
                    if thumb_ok:
                        self.storage.remove_file(thumb_path)
                    if subtitle_name:
                        self.storage.remove_file(self.storage.subtitle_file_path(subtitle_name))
                    return

                # Keep display filename extension synchronized with actual container
                if not job.filename.lower().endswith(f".{clean_ext}"):
                    stem = Path(job.filename).stem
                    job.filename = f"{stem}.{clean_ext}"

                media = MediaItem(
                    id=library_id,
                    job_id=job.id,
                    title=job.title,
                    filename=job.filename,
                    stored_name=stored_name,
                    thumbnail_name=thumb_name if thumb_ok else None,
                    subtitle_name=subtitle_name,
                    subtitle_lang=subtitle_lang if subtitle_name else None,
                    media_kind="audio" if is_audio else "video",
                    platform_id=job.platform_id,
                    platform_name=job.platform_name,
                    source_url=job.source_url,
                    format=clean_ext,
                    mime_type=mime_type,
                    file_size_bytes=final_size,
                    duration_seconds=probe.duration_seconds,
                    resolution=None if is_audio else probe.resolution,
                    width=None if is_audio else probe.width,
                    height=None if is_audio else probe.height,
                    codec=probe.codec,
                )
                session.add(media)

                job.status = "completed"
                job.format = clean_ext
                job.media_kind = "audio" if is_audio else "video"
                job.mime_type = mime_type
                job.bytes_downloaded = final_size
                job.total_bytes = final_size
                job.progress_percent = 100.0
                job.speed_bytes_per_sec = 0.0
                job.average_speed_bytes_per_sec = avg_speed
                job.eta_seconds = 0.0
                job.library_item_id = library_id
                job.completed_at = datetime.now(timezone.utc)
                if thumb_ok:
                    job.thumbnail_url = f"/api/v1/library/{library_id}/thumbnail"
                await session.commit()
                await session.refresh(job)
                completed_payload = _serialize_job(job)
                completed_job = job

            self._stream_urls.pop(job_id, None)
            self._job_specs.pop(job_id, None)
            await self._record_history(completed_job)
            await self.ws_manager.broadcast("job.completed", completed_payload)

        except _JobCancelledSignal:
            await self._finalize_cancelled(job_id)
        except _JobPausedSignal:
            await self._finalize_paused(
                job_id,
                self.storage.job_temp_bytes(job_id) or last_bytes["downloaded"],
                last_bytes["total"],
                True,
            )
        except FluxaError as exc:
            await self._finalize_failed(
                job_id,
                code=exc.code,
                message=exc.message,
                recovery=exc.recovery,
                retryable=False,
            )
        except asyncio.CancelledError:
            if job_id in self._cancel_flags:
                await self._finalize_cancelled(job_id)
            else:
                await self._finalize_paused(
                    job_id,
                    self.storage.job_temp_bytes(job_id) or last_bytes["downloaded"],
                    last_bytes["total"],
                    True,
                )
        except Exception as exc:
            msg, hint = friendly_ytdlp_error(exc)
            logger.info("yt-dlp download failed for %s: %s", job_id, msg)
            retryable = any(k in msg.lower() for k in ("timed out", "timeout", "connection", "temporary"))
            await self._finalize_failed(
                job_id,
                code="YTDLP_DOWNLOAD_ERROR",
                message=msg,
                recovery=hint,
                retryable=retryable,
            )
        finally:
            self._active_tasks.pop(job_id, None)
            self._pause_flags.discard(job_id)
            self._cancel_flags.discard(job_id)
            self.wake()

    async def _run_job(self, job_id: str) -> None:
        part_path = self.storage.part_file_path(job_id)
        session_maker = get_session_maker()

        async with session_maker() as session:
            job = await session.get(DownloadJob, job_id)
            if job is None:
                return
            current_url = self._stream_urls.get(job_id) or job.stream_url or job.source_url
            accept_ranges = job.accept_ranges
            total_bytes = job.total_bytes
            expected_etag = job.etag
            fmt = job.format
            mime_type = job.mime_type or f"video/{fmt}"
            platform_id = job.platform_id
            quality_id = job.quality_id
            persisted_engine = job.engine
            persisted_selector = job.format_selector
            media_kind = job.media_kind or "video"
            audio_bitrate = job.audio_bitrate
            subtitle_lang = job.subtitle_lang

        spec = self._job_specs.get(job_id) or {}
        engine = (
            spec.get("engine")
            or persisted_engine
            or ("direct" if platform_id in ("direct_mp4", "direct_webm") else "ytdlp")
        )
        if engine == "ytdlp":
            await self._run_ytdlp_job(
                job_id=job_id,
                source_url=current_url,
                quality_id=quality_id,
                format_selector=spec.get("format_selector") or persisted_selector,
                media_kind=media_kind,
                target_format=fmt,
                audio_bitrate=audio_bitrate,
                subtitle_lang=subtitle_lang,
            )
            return

        resume_offset = 0
        if accept_ranges and part_path.exists():
            resume_offset = part_path.stat().st_size

        bytes_written = resume_offset
        started_monotonic = time.monotonic()
        session_start_bytes = resume_offset
        last_sample_time = started_monotonic
        last_sample_bytes = resume_offset
        last_broadcast_time = 0.0
        speed_ema = 0.0

        timeout = httpx.Timeout(
            connect=self.settings.request_timeout_seconds,
            read=max(self.settings.request_timeout_seconds, 60.0),
            write=30.0,
            pool=self.settings.request_timeout_seconds,
        )

        try:
            async with httpx.AsyncClient(follow_redirects=False, timeout=timeout, verify=True) as client:
                final_url = current_url
                response_ctx = None
                for _ in range(self.settings.max_redirect_hops + 1):
                    await validate_remote_url(final_url, self.settings)
                    req_headers = {"User-Agent": "FLUXA/1.0 (+download-engine)"}
                    if resume_offset > 0:
                        req_headers["Range"] = f"bytes={resume_offset}-"
                        if expected_etag:
                            req_headers["If-Range"] = expected_etag

                    req = client.build_request("GET", final_url, headers=req_headers)
                    resp = await client.send(req, stream=True)
                    if resp.status_code in REDIRECT_STATUSES:
                        location = resp.headers.get("location")
                        await resp.aclose()
                        if not location:
                            raise FluxaError(
                                code="INVALID_REDIRECT",
                                message="Remote server returned a redirect without a target location.",
                                status_code=502,
                            )
                        final_url = urljoin(final_url, location)
                        continue
                    response_ctx = resp
                    break

                if response_ctx is None:
                    raise FluxaError(
                        code="TOO_MANY_REDIRECTS",
                        message="Too many redirects while downloading media.",
                        status_code=502,
                        recovery="Re-analyze the direct final video URL.",
                    )

                try:
                    status_code = response_ctx.status_code
                    if status_code == 416 and total_bytes and resume_offset >= total_bytes:
                        # Already completely downloaded
                        pass
                    else:
                        if status_code >= 400:
                            raise FluxaError(
                                code="UPSTREAM_ERROR",
                                message=f"Upstream server returned HTTP {status_code}.",
                                status_code=502,
                                recovery="The link may have expired. Re-analyze the URL and retry.",
                            )

                        hdrs = {k.lower(): v for k, v in response_ctx.headers.items()}
                        if "bytes" in (hdrs.get("accept-ranges") or "").lower():
                            accept_ranges = True
                        if hdrs.get("etag"):
                            expected_etag = hdrs["etag"]
                        resp_mime = (hdrs.get("content-type") or "").split(";", 1)[0].strip().lower()
                        if resp_mime.startswith("video/"):
                            mime_type = resp_mime

                        # Determine whether appending or starting fresh
                        if status_code == 206 and resume_offset > 0:
                            mode = "ab"
                            content_range = hdrs.get("content-range") or ""
                            if "/" in content_range:
                                tail = content_range.rsplit("/", 1)[-1].strip()
                                if tail.isdigit():
                                    total_bytes = int(tail)
                        else:
                            mode = "wb"
                            resume_offset = 0
                            bytes_written = 0
                            session_start_bytes = 0
                            last_sample_bytes = 0
                            cl = hdrs.get("content-length")
                            if cl and cl.isdigit():
                                total_bytes = int(cl)

                        if total_bytes and total_bytes > self.settings.max_file_size_bytes:
                            raise FluxaError(
                                code="FILE_TOO_LARGE",
                                message=f"File exceeds the server limit of {self.settings.max_file_size_mb} MB.",
                                status_code=413,
                                recovery="Raise MAX_FILE_SIZE_MB in backend settings or select a smaller file.",
                            )

                        # Check managed storage capacity ceiling
                        existing_used = self.storage.total_managed_bytes()
                        remaining_for_this = (total_bytes - resume_offset) if total_bytes else 0
                        if existing_used + max(0, remaining_for_this) > self.settings.storage_limit_bytes:
                            raise FluxaError(
                                code="INSUFFICIENT_STORAGE",
                                message="Managed storage limit reached.",
                                status_code=507,
                                recovery="Delete unused videos from Library or increase STORAGE_LIMIT_MB.",
                            )

                        # Persist discovered headers upfront
                        async with session_maker() as session:
                            j = await session.get(DownloadJob, job_id)
                            if j is not None:
                                j.accept_ranges = accept_ranges
                                j.total_bytes = total_bytes
                                j.etag = expected_etag
                                j.mime_type = mime_type
                                await session.commit()

                        with open(part_path, mode) as fh:
                            async for chunk in response_ctx.aiter_bytes(
                                chunk_size=self.settings.download_chunk_size_bytes
                            ):
                                if job_id in self._cancel_flags:
                                    fh.flush()
                                    await self._finalize_cancelled(job_id)
                                    return
                                if job_id in self._pause_flags:
                                    fh.flush()
                                    await self._finalize_paused(
                                        job_id, bytes_written, total_bytes, accept_ranges
                                    )
                                    return

                                if bytes_written + len(chunk) > self.settings.max_file_size_bytes:
                                    self.storage.remove_file(part_path)
                                    raise FluxaError(
                                        code="FILE_TOO_LARGE",
                                        message=f"Download exceeded the {self.settings.max_file_size_mb} MB file limit.",
                                        status_code=413,
                                        recovery="Increase MAX_FILE_SIZE_MB on the backend if needed.",
                                    )

                                if self.storage.total_managed_bytes() + len(chunk) > self.settings.storage_limit_bytes:
                                    raise FluxaError(
                                        code="INSUFFICIENT_STORAGE",
                                        message="Managed storage quota exceeded during download.",
                                        status_code=507,
                                        recovery="Free up space in the Media Library and retry.",
                                    )

                                fh.write(chunk)
                                bytes_written += len(chunk)

                                now = time.monotonic()
                                dt_sample = now - last_sample_time
                                if dt_sample >= 0.2:
                                    instant = (bytes_written - last_sample_bytes) / dt_sample
                                    speed_ema = instant if speed_ema == 0.0 else (0.35 * instant + 0.65 * speed_ema)
                                    last_sample_time = now
                                    last_sample_bytes = bytes_written

                                if now - last_broadcast_time >= 0.25:
                                    last_broadcast_time = now
                                    pct = (
                                        round(min(99.9, (bytes_written / total_bytes) * 100.0), 2)
                                        if total_bytes and total_bytes > 0
                                        else 0.0
                                    )
                                    eta = (
                                        round((total_bytes - bytes_written) / speed_ema, 1)
                                        if total_bytes and speed_ema > 0
                                        else None
                                    )
                                    async with session_maker() as session:
                                        j = await session.get(DownloadJob, job_id)
                                        if j is not None:
                                            j.bytes_downloaded = bytes_written
                                            j.total_bytes = total_bytes
                                            j.progress_percent = pct
                                            j.speed_bytes_per_sec = round(speed_ema, 1)
                                            j.eta_seconds = eta
                                            await session.commit()
                                            await session.refresh(j)
                                            await self.ws_manager.broadcast("job.progress", _serialize_job(j))
                            fh.flush()
                finally:
                    await response_ctx.aclose()

            if job_id in self._cancel_flags:
                await self._finalize_cancelled(job_id)
                return
            if job_id in self._pause_flags:
                await self._finalize_paused(job_id, bytes_written, total_bytes, accept_ranges)
                return

            # Move temp .part file into managed library
            final_size = part_path.stat().st_size if part_path.exists() else bytes_written
            elapsed = max(0.05, time.monotonic() - started_monotonic)
            avg_speed = round(max(0, bytes_written - session_start_bytes) / elapsed, 1)

            library_id = str(uuid.uuid4())
            clean_ext = fmt if fmt in ("mp4", "webm", "m4v", "mov", "mkv") else "mp4"
            stored_name = f"{library_id}.{clean_ext}"
            final_path: Path = self.storage.move_to_library(part_path, stored_name)

            # Real ffprobe metadata & ffmpeg thumbnail extraction
            probe = await probe_media_file(final_path)
            thumb_name = f"{library_id}.jpg"
            thumb_path = self.storage.thumbnail_file_path(thumb_name)
            thumb_ok = await generate_thumbnail(final_path, thumb_path, probe.duration_seconds)

            async with session_maker() as session:
                job = await session.get(DownloadJob, job_id)
                if job is None:
                    self.storage.remove_file(final_path)
                    if thumb_ok:
                        self.storage.remove_file(thumb_path)
                    return

                media = MediaItem(
                    id=library_id,
                    job_id=job.id,
                    title=job.title,
                    filename=job.filename,
                    stored_name=stored_name,
                    thumbnail_name=thumb_name if thumb_ok else None,
                    platform_id=job.platform_id,
                    platform_name=job.platform_name,
                    source_url=job.source_url,
                    format=clean_ext,
                    mime_type=mime_type,
                    file_size_bytes=final_size,
                    duration_seconds=probe.duration_seconds,
                    resolution=probe.resolution,
                    width=probe.width,
                    height=probe.height,
                    codec=probe.codec,
                )
                session.add(media)

                job.status = "completed"
                job.bytes_downloaded = final_size
                job.total_bytes = final_size
                job.progress_percent = 100.0
                job.speed_bytes_per_sec = 0.0
                job.average_speed_bytes_per_sec = avg_speed
                job.eta_seconds = 0.0
                job.library_item_id = library_id
                job.completed_at = datetime.now(timezone.utc)
                if thumb_ok:
                    job.thumbnail_url = f"/api/v1/library/{library_id}/thumbnail"
                await session.commit()
                await session.refresh(job)
                completed_payload = _serialize_job(job)
                completed_job = job

            self._stream_urls.pop(job_id, None)
            await self._record_history(completed_job)
            await self.ws_manager.broadcast("job.completed", completed_payload)

        except asyncio.CancelledError:
            if job_id in self._cancel_flags:
                await self._finalize_cancelled(job_id)
            else:
                await self._finalize_paused(job_id, bytes_written, total_bytes, accept_ranges)
            return
        except FluxaError as exc:
            await self._finalize_failed(
                job_id,
                code=exc.code,
                message=exc.message,
                recovery=exc.recovery,
                retryable=False,
            )
        except httpx.HTTPError as exc:
            await self._finalize_failed(
                job_id,
                code="NETWORK_ERROR",
                message=f"Network interruption during download: {exc.__class__.__name__}.",
                recovery="Check connectivity and click Retry to continue.",
                retryable=True,
            )
        except Exception as exc:
            logger.exception("Unexpected download worker failure for job %s", job_id)
            await self._finalize_failed(
                job_id,
                code="WORKER_ERROR",
                message=f"Unexpected download error: {exc.__class__.__name__}.",
                recovery="Try retrying the download or re-analyzing the source URL.",
                retryable=False,
            )
        finally:
            self._active_tasks.pop(job_id, None)
            self._pause_flags.discard(job_id)
            self._cancel_flags.discard(job_id)
            self.wake()
