from fastapi import APIRouter, Depends, Request

from app.api.deps import client_ip, get_analyzer, get_app_settings, require_auth
from app.core.config import Settings
from app.core.rate_limit import get_rate_limiter
from app.schemas.analyze import AnalyzeRequest, AnalyzeResponse, PlaylistAnalyzeResponse
from app.services.analyzer import UrlAnalyzerService

router = APIRouter(tags=["analyze"], dependencies=[Depends(require_auth)])


@router.post("/analyze", response_model=AnalyzeResponse)
async def analyze_url(
    payload: AnalyzeRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    analyzer: UrlAnalyzerService = Depends(get_analyzer),
) -> AnalyzeResponse:
    await get_rate_limiter().check(
        key=f"analyze:{client_ip(request)}",
        limit=settings.analyze_rate_limit_per_min,
        window_seconds=60,
    )
    return await analyzer.analyze(payload.url, settings)


@router.post("/analyze/playlist", response_model=PlaylistAnalyzeResponse)
async def analyze_playlist_url(
    payload: AnalyzeRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    analyzer: UrlAnalyzerService = Depends(get_analyzer),
) -> PlaylistAnalyzeResponse:
    await get_rate_limiter().check(
        key=f"analyze:{client_ip(request)}",
        limit=settings.analyze_rate_limit_per_min,
        window_seconds=60,
    )
    return await analyzer.analyze_playlist(payload.url, settings)
