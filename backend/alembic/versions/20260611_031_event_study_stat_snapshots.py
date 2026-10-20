"""PERF event study statistic snapshots."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260611_031"
down_revision = "20260611_030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "event_study_stat_snapshots",
        sa.Column("snapshot_scope", sa.String(length=64), nullable=False),
        sa.Column("query_version", sa.String(length=32), nullable=False),
        sa.Column("window_days", sa.Integer(), nullable=False),
        sa.Column("source_latest_date", sa.Date(), nullable=True),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("horizon_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("snapshot_scope", "query_version", "window_days", name="pk_event_study_stat_snapshots"),
    )
    op.create_index("idx_event_study_stat_snapshots_generated", "event_study_stat_snapshots", ["generated_at"])
    op.create_index("idx_event_study_stat_snapshots_source_latest", "event_study_stat_snapshots", ["source_latest_date"])


def downgrade() -> None:
    op.drop_index("idx_event_study_stat_snapshots_source_latest", table_name="event_study_stat_snapshots")
    op.drop_index("idx_event_study_stat_snapshots_generated", table_name="event_study_stat_snapshots")
    op.drop_table("event_study_stat_snapshots")
