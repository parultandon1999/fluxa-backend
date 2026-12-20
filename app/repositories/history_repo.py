from typing import List, Optional, Tuple

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.history_entry import DownloadHistory


class HistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, entry: DownloadHistory) -> DownloadHistory:
        self.session.add(entry)
        await self.session.commit()
        await self.session.refresh(entry)
        return entry

    async def list_entries(
        self,
        search: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[DownloadHistory], int]:
        stmt = select(DownloadHistory)
        count_stmt = select(func.count()).select_from(DownloadHistory)

        if status and status.strip():
            stmt = stmt.where(DownloadHistory.status == status.strip())
            count_stmt = count_stmt.where(DownloadHistory.status == status.strip())

        if search and search.strip():
            like = f"%{search.strip()}%"
            cond = or_(
                DownloadHistory.title.ilike(like),
                DownloadHistory.filename.ilike(like),
                DownloadHistory.platform_name.ilike(like),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        stmt = stmt.order_by(DownloadHistory.created_at.desc()).limit(limit).offset(offset)
        rows = list((await self.session.execute(stmt)).scalars().all())
        total = int((await self.session.execute(count_stmt)).scalar_one())
        return rows, total

    async def count_all(self) -> int:
        return int(
            (await self.session.execute(select(func.count()).select_from(DownloadHistory))).scalar_one()
        )

    async def clear_all(self) -> int:
        total = await self.count_all()
        await self.session.execute(delete(DownloadHistory))
        await self.session.commit()
        return total
