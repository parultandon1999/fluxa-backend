from typing import Optional

from fastapi import Depends, Header, Query, Request

from app.core.config import Settings, get_settings
from app.core.errors import FluxaError
from app.core.security import verify_auth_token
from app.services.analyzer import UrlAnalyzerService
from app.services.storage import StorageService
from app.services.ws_manager import WebSocketManager
from app.workers.download_manager import DownloadManager


def get_app_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", get_settings())


def get_storage(request: Request) -> StorageService:
    return request.app.state.storage


def get_ws_manager(request: Request) -> WebSocketManager:
    return request.app.state.ws_manager


def get_download_manager(request: Request) -> DownloadManager:
    return request.app.state.download_manager


def get_analyzer(request: Request) -> UrlAnalyzerService:
    return request.app.state.analyzer


def require_auth(
    settings: Settings = Depends(get_app_settings),
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None),
    token: Optional[str] = Query(default=None),
) -> None:
    if not settings.auth_required:
        return
    provided = x_api_key or token
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not verify_auth_token(provided, settings):
        raise FluxaError(
            code="UNAUTHORIZED",
            message="Valid API credentials are required.",
            status_code=401,
            recovery="Provide a valid Bearer token or X-API-Key header.",
        )


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
