from fastapi import APIRouter

from app.api.v1 import analytics, analyze, downloads, health, history, library, settings, ws

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(analyze.router)
api_router.include_router(downloads.router)
api_router.include_router(library.router)
api_router.include_router(history.router)
api_router.include_router(analytics.router)
api_router.include_router(settings.router)
api_router.include_router(ws.router)
