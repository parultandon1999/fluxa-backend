import logging
import uuid
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import FluxaError
from app.core.logging import configure_logging
from app.core.rate_limit import RateLimiter, set_rate_limiter
from app.database.session import create_tables, dispose_engine, init_db_engine
from app.services.analyzer import UrlAnalyzerService
from app.services.storage import StorageService
from app.services.ws_manager import WebSocketManager
from app.workers.download_manager import DownloadManager

logger = logging.getLogger(__name__)


def create_app(override_settings: Optional[Settings] = None) -> FastAPI:
    cfg = override_settings or get_settings()
    configure_logging(cfg.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db_engine(cfg.database_url)
        await create_tables()

        limiter = RateLimiter(cfg.redis_url)
        await limiter.init()
        set_rate_limiter(limiter)

        storage = StorageService(cfg)
        ws_manager = WebSocketManager()
        analyzer = UrlAnalyzerService()
        dl_manager = DownloadManager(cfg, storage, ws_manager)

        app.state.settings = cfg
        app.state.storage = storage
        app.state.ws_manager = ws_manager
        app.state.analyzer = analyzer
        app.state.download_manager = dl_manager

        await dl_manager.start()
        logger.info("FLUXA backend started", extra={"event": "startup"})
        try:
            yield
        finally:
            await dl_manager.stop()
            await ws_manager.close_all()
            await limiter.close()
            await dispose_engine()
            logger.info("FLUXA backend stopped", extra={"event": "shutdown"})

    app = FastAPI(
        title="FLUXA API",
        version=cfg.app_version,
        description="Universal Video Downloader & Media Management Platform API",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key", "Range"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "X-Request-ID"],
    )

    @app.middleware("http")
    async def security_headers_and_request_id(request: Request, call_next):
        req_id = f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = req_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return response

    @app.exception_handler(FluxaError)
    async def fluxa_error_handler(request: Request, exc: FluxaError):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "recovery": exc.recovery,
                    "request_id": getattr(request.state, "request_id", None),
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        first_err = exc.errors()[0] if exc.errors() else {}
        field = ".".join(str(p) for p in first_err.get("loc", [])) or "request"
        msg = first_err.get("msg", "Invalid request payload.")
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": f"Invalid field '{field}': {msg}",
                    "recovery": "Check the submitted fields and try again.",
                    "request_id": getattr(request.state, "request_id", None),
                }
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        logger.exception("Unhandled server exception", extra={"request_id": getattr(request.state, "request_id", None)})
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "An unexpected server error occurred.",
                    "recovery": "Try again shortly or check backend logs.",
                    "request_id": getattr(request.state, "request_id", None),
                }
            },
        )

    app.include_router(api_router)
    return app


app = create_app()
