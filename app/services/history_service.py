from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.repositories.history_repo import HistoryRepository
from app.schemas.common import BulkActionResponse
from app.schemas.history import HistoryEntryResponse, HistoryListResponse


class HistoryService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = HistoryRepository(session)

    async def list_entries(
        self,
        search: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> HistoryListResponse:
        rows, total = await self.repo.list_entries(search=search, status=status, limit=limit, offset=offset)
        return HistoryListResponse(
            items=[HistoryEntryResponse.model_validate(r) for r in rows],
            total=total,
        )

    async def clear_all(self) -> BulkActionResponse:
        removed = await self.repo.clear_all()
        return BulkActionResponse(
            affected_count=removed,
            message=f"Cleared {removed} history entry(ies).",
        )
