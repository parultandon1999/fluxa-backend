from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.download_job import DownloadJob

STATUS_FILTERS = {
    "active": ("downloading",),
    "queued": ("queued", "paused"),
    "completed": ("completed",),
    "failed": ("failed", "cancelled"),
}


class DownloadRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(self, job: DownloadJob) -> DownloadJob:
        self.session.add(job)
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def get(self, job_id: str) -> Optional[DownloadJob]:
        return await self.session.get(DownloadJob, job_id)

    async def save(self, job: DownloadJob) -> DownloadJob:
        await self.session.commit()
        await self.session.refresh(job)
        return job

    async def delete(self, job: DownloadJob) -> None:
        await self.session.delete(job)
        await self.session.commit()

    async def list_jobs(
        self,
        category: str = "all",
        search: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Tuple[List[DownloadJob], int]:
        stmt = select(DownloadJob)
        count_stmt = select(func.count()).select_from(DownloadJob)

        if category in STATUS_FILTERS:
            statuses = STATUS_FILTERS[category]
            stmt = stmt.where(DownloadJob.status.in_(statuses))
            count_stmt = count_stmt.where(DownloadJob.status.in_(statuses))

        if search and search.strip():
            like = f"%{search.strip()}%"
            cond = or_(
                DownloadJob.title.ilike(like),
                DownloadJob.filename.ilike(like),
                DownloadJob.platform_name.ilike(like),
            )
            stmt = stmt.where(cond)
            count_stmt = count_stmt.where(cond)

        stmt = (
            stmt.order_by(DownloadJob.priority.desc(), DownloadJob.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        total = int((await self.session.execute(count_stmt)).scalar_one())
        return list(rows), total

    async def counts(self) -> Dict[str, int]:
        rows = (
            await self.session.execute(
                select(DownloadJob.status, func.count()).group_by(DownloadJob.status)
            )
        ).all()
        by_status = {status: int(cnt) for status, cnt in rows}
        return {
            "all": sum(by_status.values()),
            "active": by_status.get("downloading", 0),
            "queued": by_status.get("queued", 0) + by_status.get("paused", 0),
            "completed": by_status.get("completed", 0),
            "failed": by_status.get("failed", 0) + by_status.get("cancelled", 0),
        }

    async def list_by_statuses(self, statuses: Tuple[str, ...]) -> List[DownloadJob]:
        stmt = (
            select(DownloadJob)
            .where(DownloadJob.status.in_(statuses))
            .order_by(DownloadJob.priority.desc(), DownloadJob.created_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())
