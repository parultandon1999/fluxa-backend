"""Optional ARQ + Redis worker entrypoint for horizontally scaled production deployments.

Run with:
    arq app.workers.arq_worker.WorkerSettings
"""
from app.core.config import get_settings
from app.database.session import init_db_engine
from app.services.storage import StorageService
from app.services.ws_manager import WebSocketManager
from app.workers.download_manager import DownloadManager


async def process_download_job(ctx: dict, job_id: str) -> str:
    manager: DownloadManager = ctx["manager"]
    await manager._run_job(job_id)
    return job_id


async def startup(ctx: dict) -> None:
    settings = get_settings()
    init_db_engine(settings.database_url)
    storage = StorageService(settings)
    ws_manager = WebSocketManager()
    ctx["manager"] = DownloadManager(settings, storage, ws_manager)


async def shutdown(ctx: dict) -> None:
    manager: DownloadManager | None = ctx.get("manager")
    if manager is not None:
        await manager.stop()


def _parse_redis_settings():
    from arq.connections import RedisSettings  # type: ignore

    settings = get_settings()
    return RedisSettings.from_dsn(settings.redis_url or "redis://localhost:6379/0")


class WorkerSettings:
    functions = [process_download_job]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = _parse_redis_settings()
    max_jobs = 4
