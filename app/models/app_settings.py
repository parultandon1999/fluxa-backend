from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, utc_now


class AppSettings(Base):
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    max_concurrent_downloads: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    default_quality: Mapped[str] = mapped_column(String(16), nullable=False, default="original")
    auto_retry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    filename_format: Mapped[str] = mapped_column(String(64), nullable=False, default="{title}")
    clipboard_suggestions: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)
