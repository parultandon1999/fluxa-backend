"""Persist job execution specs, audio kind, and subtitle metadata.

Revision ID: 0002_job_specs_and_subtitles
Revises: 0001_initial_schema
Create Date: 2026-12-20
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_job_specs_and_subtitles"
down_revision: Union[str, None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("download_jobs") as batch_op:
        batch_op.add_column(
            sa.Column("media_kind", sa.String(length=16), nullable=False, server_default="video")
        )
        batch_op.add_column(
            sa.Column("engine", sa.String(length=16), nullable=False, server_default="direct")
        )
        batch_op.add_column(sa.Column("stream_url", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("format_selector", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("audio_bitrate", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("subtitle_lang", sa.String(length=24), nullable=True))

    with op.batch_alter_table("media_items") as batch_op:
        batch_op.add_column(sa.Column("subtitle_name", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("subtitle_lang", sa.String(length=24), nullable=True))
        batch_op.add_column(
            sa.Column("media_kind", sa.String(length=16), nullable=False, server_default="video")
        )


def downgrade() -> None:
    with op.batch_alter_table("media_items") as batch_op:
        batch_op.drop_column("media_kind")
        batch_op.drop_column("subtitle_lang")
        batch_op.drop_column("subtitle_name")

    with op.batch_alter_table("download_jobs") as batch_op:
        batch_op.drop_column("subtitle_lang")
        batch_op.drop_column("audio_bitrate")
        batch_op.drop_column("format_selector")
        batch_op.drop_column("stream_url")
        batch_op.drop_column("engine")
        batch_op.drop_column("media_kind")
