"""DB-002H market backfill PostgreSQL runtime tables."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260609_022"
down_revision = "20260609_021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_calendar",
        sa.Column("cal_date", sa.Date(), primary_key=True),
        sa.Column("is_open", sa.Integer(), nullable=False),
        sa.Column("pretrade_date", sa.Date(), nullable=True),
        sa.Column("exchange", sa.String(length=20), nullable=False, server_default="SSE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_trade_calendar_exchange_open", "trade_calendar", ["exchange", "is_open", "cal_date"])

    op.create_table(
        "fund_daily",
        sa.Column("ts_code", sa.String(length=24), primary_key=True),
        sa.Column("trade_date", sa.Date(), primary_key=True),
        sa.Column("open", sa.Numeric(20, 4), nullable=True),
        sa.Column("high", sa.Numeric(20, 4), nullable=True),
        sa.Column("low", sa.Numeric(20, 4), nullable=True),
        sa.Column("close", sa.Numeric(20, 4), nullable=True),
        sa.Column("pre_close", sa.Numeric(20, 4), nullable=True),
        sa.Column("change", sa.Numeric(20, 4), nullable=True),
        sa.Column("pct_chg", sa.Numeric(20, 8), nullable=True),
        sa.Column("vol", sa.Numeric(20, 4), nullable=True),
        sa.Column("amount", sa.Numeric(20, 4), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_fund_daily_trade_date", "fund_daily", ["trade_date"])


def downgrade() -> None:
    op.drop_index("idx_fund_daily_trade_date", table_name="fund_daily")
    op.drop_table("fund_daily")
    op.drop_index("idx_trade_calendar_exchange_open", table_name="trade_calendar")
    op.drop_table("trade_calendar")
