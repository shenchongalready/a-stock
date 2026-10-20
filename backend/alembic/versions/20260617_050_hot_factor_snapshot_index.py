"""Add EXPLAIN-driven hot index for factor snapshot percentiles.

Revision ID: 20260617_050
Revises: 20260617_049
Create Date: 2026-06-17
"""

from __future__ import annotations

from alembic import op


revision = "20260617_050"
down_revision = "20260617_049"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_ts_factor_snapshots_source_date_name_value
        ON ts_factor_snapshots(source, factor_date, factor_name)
        INCLUDE (factor_value)
        WHERE factor_value IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_ts_factor_snapshots_source_date_name_value")
