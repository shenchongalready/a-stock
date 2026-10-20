"""validation_rows daily_basic perf: daily_returns ADD valuation/liquidity factor columns.

The daily_basic validation variant (pe_ttm / pb / ps_ttm / turnover_rate / volume_ratio factors)
read factor_value from ts_daily_basic and computed fwd_return via two ts_daily_quotes LATERAL
lookups. Carry these same-day basic columns into daily_returns (turnover_rate already lives there)
so the variant reads everything off the plain daily_returns table — no ts_daily_basic /
ts_daily_quotes hypertable join at all (same treatment as total_mv in 076). Codex re-runs
refresh_daily_returns to backfill the new columns.

Revision ID: 20260626_077
Revises: 20260626_076
Create Date: 2026-06-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260626_077"
down_revision = "20260626_076"
branch_labels = None
depends_on = None

_COLUMNS = ("pe_ttm", "pb", "ps_ttm", "volume_ratio")


def upgrade() -> None:
    for col in _COLUMNS:
        op.add_column("daily_returns", sa.Column(col, sa.Float(), nullable=True))


def downgrade() -> None:
    for col in reversed(_COLUMNS):
        op.drop_column("daily_returns", col)
