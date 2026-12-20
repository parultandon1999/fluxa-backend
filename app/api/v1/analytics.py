from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_auth
from app.database.session import get_db_session
from app.schemas.analytics import AnalyticsResponse
from app.services.analytics_service import AnalyticsService

router = APIRouter(prefix="/analytics", tags=["analytics"], dependencies=[Depends(require_auth)])


@router.get("", response_model=AnalyticsResponse)
async def get_analytics(session: AsyncSession = Depends(get_db_session)) -> AnalyticsResponse:
    return await AnalyticsService(session).get_analytics()
