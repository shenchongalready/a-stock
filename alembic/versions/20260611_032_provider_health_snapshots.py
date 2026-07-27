"""PERF provider health snapshots."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260611_032"
down_revision = "20260611_031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "provider_health_snapshots",
        sa.Column("snapshot_scope", sa.String(length=64), nullable=False),
        sa.Column("query_version", sa.String(length=32), nullable=False),
        sa.Column("window_minutes", sa.Integer(), nullable=False),
        sa.Column("provider_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("providers", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("snapshot_scope", "query_version", "window_minutes", name="pk_provider_health_snapshots"),
    )
    op.create_index("idx_provider_health_snapshots_generated", "provider_health_snapshots", ["generated_at"])


def downgrade() -> None:
    op.drop_index("idx_provider_health_snapshots_generated", table_name="provider_health_snapshots")
    op.drop_table("provider_health_snapshots")
