from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_settings import AppSettings


class SettingsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_or_create(self) -> AppSettings:
        row = await self.session.get(AppSettings, 1)
        if row is None:
            row = AppSettings(id=1)
            self.session.add(row)
            await self.session.commit()
            await self.session.refresh(row)
        return row

    async def save(self, row: AppSettings) -> AppSettings:
        await self.session.commit()
        await self.session.refresh(row)
        return row
