"""validation_rows perf: daily_returns ADD COLUMN total_mv.

validation_rows' daily_quotes variant needs same-day total_mv (market-cap weight for the
risk-model neutralization). Joining ts_daily_basic for it planned as a full-table hash (118M-row
ChunkAppend) / a per-row LATERAL. Since the daily_returns refresh already LEFT JOINs ts_daily_basic
(for turnover_rate), carry same-day total_mv into daily_returns too — then validation_rows reads
``d.total_mv`` straight off the plain daily_returns table, with NO ts_daily_basic join at all
(no chunk fan-out, no full-table hash). Codex re-runs refresh_daily_returns to backfill the column.

Revision ID: 20260626_076
Revises: 20260626_075
Create Date: 2026-06-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260626_076"
down_revision = "20260626_075"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("daily_returns", sa.Column("total_mv", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("daily_returns", "total_mv")
