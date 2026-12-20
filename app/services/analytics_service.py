from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.download_job import DownloadJob
from app.schemas.analytics import AnalyticsResponse, DailySeriesPoint, PlatformStat


class AnalyticsService:
    """Computes live analytics strictly from persisted DownloadJob rows."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_analytics(self) -> AnalyticsResponse:
        rows = (await self.session.execute(select(DownloadJob))).scalars().all()

        total = len(rows)
        successful = sum(1 for r in rows if r.status == "completed")
        failed = sum(1 for r in rows if r.status in ("failed", "cancelled"))
        active = sum(1 for r in rows if r.status == "downloading")
        queued = sum(1 for r in rows if r.status in ("queued", "paused"))
        total_bytes = sum(int(r.bytes_downloaded or 0) for r in rows if r.status == "completed")

        speeds = [
            float(r.average_speed_bytes_per_sec)
            for r in rows
            if r.status == "completed" and r.average_speed_bytes_per_sec and r.average_speed_bytes_per_sec > 0
        ]
        avg_speed = round(sum(speeds) / len(speeds), 1) if speeds else None

        by_platform: dict[str, dict] = {}
        for r in rows:
            bucket = by_platform.setdefault(
                r.platform_id,
                {
                    "platform_id": r.platform_id,
                    "platform_name": r.platform_name,
                    "count": 0,
                    "bytes_downloaded": 0,
                },
            )
            bucket["count"] += 1
            if r.status == "completed":
                bucket["bytes_downloaded"] += int(r.bytes_downloaded or 0)

        platform_breakdown = [
            PlatformStat(**data)
            for data in sorted(by_platform.values(), key=lambda x: x["count"], reverse=True)
        ]

        today = datetime.now(timezone.utc).date()
        daily_map: dict[str, dict] = defaultdict(
            lambda: {"count": 0, "completed": 0, "failed": 0, "bytes_downloaded": 0}
        )
        for offset in range(13, -1, -1):
            day_str = (today - timedelta(days=offset)).isoformat()
            _ = daily_map[day_str]

        cutoff = today - timedelta(days=13)
        for r in rows:
            created_date = r.created_at.date()
            if created_date < cutoff:
                continue
            key = created_date.isoformat()
            daily_map[key]["count"] += 1
            if r.status == "completed":
                daily_map[key]["completed"] += 1
                daily_map[key]["bytes_downloaded"] += int(r.bytes_downloaded or 0)
            elif r.status in ("failed", "cancelled"):
                daily_map[key]["failed"] += 1

        daily_series = [
            DailySeriesPoint(date=day, **vals) for day, vals in sorted(daily_map.items())
        ]

        # Silence unused import hint
        _ = func

        return AnalyticsResponse(
            total_downloads=total,
            successful_downloads=successful,
            failed_downloads=failed,
            active_downloads=active,
            queued_downloads=queued,
            total_bytes_downloaded=total_bytes,
            average_speed_bytes_per_sec=avg_speed,
            platform_breakdown=platform_breakdown,
            daily_series=daily_series,
        )
