from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, utc_now


class DownloadJob(Base):
    __tablename__ = "download_jobs"
    __table_args__ = (
        Index("ix_download_jobs_status", "status"),
        Index("ix_download_jobs_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    platform_id: Mapped[str] = mapped_column(String(32), nullable=False)
    platform_name: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    thumbnail_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    quality_id: Mapped[str] = mapped_column(String(64), nullable=False, default="original")
    quality_label: Mapped[str] = mapped_column(String(64), nullable=False, default="Original")
    media_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="video")
    format: Mapped[str] = mapped_column(String(16), nullable=False, default="mp4")
    mime_type: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)

    # Persisted execution spec so retries/resumes survive backend restarts
    engine: Mapped[str] = mapped_column(String(16), nullable=False, default="direct")
    stream_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    format_selector: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    audio_bitrate: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    subtitle_lang: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)

    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued")
    progress_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    bytes_downloaded: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    speed_bytes_per_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    average_speed_bytes_per_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    eta_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    accept_ranges: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    etag: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    recovery_hint: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    library_item_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)
