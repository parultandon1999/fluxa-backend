from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.media_item import MediaItem


class LibraryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, item: MediaItem) -> MediaItem:
        self.session.add(item)
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def get(self, item_id: str) -> Optional[MediaItem]:
        return await self.session.get(MediaItem, item_id)

    async def save(self, item: MediaItem) -> MediaItem:
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def delete(self, item: MediaItem) -> None:
        await self.session.delete(item)
        await self.session.commit()

    async def list_items(
        self,
        search: Optional[str] = None,
        sort: str = "date",
        order: str = "desc",
        recent_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[MediaItem], int, int]:
        stmt = select(MediaItem)
        count_stmt = select(func.count()).select_from(MediaItem)

        if search and search.strip():
            like = f"%{search.strip()}%"
            cond = or_(
                MediaItem.title.ilike(like),
                MediaItem.filename.ilike(like),
                MediaItem.platform_name.ilike(like),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        if recent_only:
            cutoff = datetime.now(timezone.utc) - timedelta(days=7)
            stmt = stmt.where(MediaItem.created_at >= cutoff)
            count_stmt = count_stmt.where(MediaItem.created_at >= cutoff)

        sort_col = {
            "name": MediaItem.title,
            "size": MediaItem.file_size_bytes,
            "date": MediaItem.created_at,
        }.get(sort, MediaItem.created_at)
        order_fn = asc if order == "asc" else desc

        stmt = stmt.order_by(order_fn(sort_col)).limit(limit).offset(offset)
        items = list((await self.session.execute(stmt)).scalars().all())
        total = int((await self.session.execute(count_stmt)).scalar_one())
        total_bytes = int(
            (await self.session.execute(select(func.coalesce(func.sum(MediaItem.file_size_bytes), 0)))).scalar_one()
        )
        return items, total, total_bytes

    async def storage_stats(self) -> Tuple[int, int]:
        row = (
            await self.session.execute(
                select(
                    func.count(MediaItem.id),
                    func.coalesce(func.sum(MediaItem.file_size_bytes), 0),
                )
            )
        ).one()
        return int(row[0]), int(row[1])
