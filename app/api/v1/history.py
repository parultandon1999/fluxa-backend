from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_auth
from app.database.session import get_db_session
from app.schemas.common import BulkActionResponse
from app.schemas.history import HistoryListResponse
from app.services.history_service import HistoryService

router = APIRouter(prefix="/history", tags=["history"], dependencies=[Depends(require_auth)])


@router.get("", response_model=HistoryListResponse)
async def list_history(
    search: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db_session),
) -> HistoryListResponse:
    return await HistoryService(session).list_entries(
        search=search,
        status=status_filter,
        limit=limit,
        offset=offset,
    )


@router.delete("", response_model=BulkActionResponse)
async def clear_history(session: AsyncSession = Depends(get_db_session)) -> BulkActionResponse:
    return await HistoryService(session).clear_all()
