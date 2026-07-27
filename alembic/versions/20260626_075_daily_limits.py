"""任务④: ts_daily_limits — Tushare authoritative daily price-limit prices (up/down).

``/analytics/market/breadth`` needs limit-up / limit-down counts. The board/ST/rounding rules
(主板 ±10% / 创业·科创 ±20% / 北交所 ±30% / ST ±5% / 新股首日 exempt) are nuanced, so we store
Tushare's authoritative ``stk_limit`` prices instead of re-deriving them. ``ts_daily_quotes`` has
no ``up_limit``/``down_limit`` column, and ALTERing that 1342-chunk hypertable to add two columns
would rewrite/lock every chunk — so this is a separate companion table joined on (ts_code, trade_date).

Plain table (NOT a hypertable): the breadth query already locks every ``ts_daily_quotes`` chunk at
planning time; a hypertable companion would double that chunk-lock footprint on the JOIN. A plain
table adds a single relation lock instead (same rationale as ``daily_returns`` in PA-5-7). Small
cardinality (~5000 codes × ~2500 days), point/range reads served by the PK + a trade_date index.

Revision ID: 20260626_075
Revises: 20260626_074
Create Date: 2026-06-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260626_075"
down_revision = "20260626_074"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ts_daily_limits",
        sa.Column("ts_code", sa.Text(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("pre_close", sa.Numeric(20, 4), nullable=True),
        sa.Column("up_limit", sa.Numeric(20, 4), nullable=True),
        sa.Column("down_limit", sa.Numeric(20, 4), nullable=True),
        sa.Column("ingest_batch_id", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("ts_code", "trade_date"),
    )
    # single-day breadth read filters by trade_date (full-market for one day)
    op.create_index("ix_ts_daily_limits_trade_date", "ts_daily_limits", ["trade_date"])


def downgrade() -> None:
    op.drop_index("ix_ts_daily_limits_trade_date", table_name="ts_daily_limits")
    op.drop_table("ts_daily_limits")
