from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_app_settings, get_download_manager, require_auth
from app.core.config import Settings
from app.database.session import get_db_session
from app.schemas.settings import SettingsResponse, UpdateSettingsRequest
from app.services.settings_service import SettingsService
from app.workers.download_manager import DownloadManager

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=[Depends(require_auth)])


@router.get("", response_model=SettingsResponse)
async def get_settings_endpoint(
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    manager: DownloadManager = Depends(get_download_manager),
) -> SettingsResponse:
    return await SettingsService(session, settings, manager).get_settings()


@router.put("", response_model=SettingsResponse)
async def update_settings_endpoint(
    payload: UpdateSettingsRequest,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_app_settings),
    manager: DownloadManager = Depends(get_download_manager),
) -> SettingsResponse:
    return await SettingsService(session, settings, manager).update_settings(payload)
