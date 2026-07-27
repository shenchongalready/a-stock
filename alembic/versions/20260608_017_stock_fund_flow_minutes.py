"""Add Timescale stock fund-flow minute facts for DB-002F."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_017"
down_revision = "20260608_016"
branch_labels = None
depends_on = None

JSONB_EMPTY = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "ts_stock_fund_flow_minutes",
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("trade_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("klt", sa.Integer(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("frequency", sa.String(length=40), nullable=False, server_default="realtime_minute"),
        sa.Column("main_net", sa.Numeric(24, 4), nullable=True),
        sa.Column("small_net", sa.Numeric(24, 4), nullable=True),
        sa.Column("medium_net", sa.Numeric(24, 4), nullable=True),
        sa.Column("big_net", sa.Numeric(24, 4), nullable=True),
        sa.Column("super_big_net", sa.Numeric(24, 4), nullable=True),
        sa.Column("net_mf_amount", sa.Numeric(24, 4), nullable=True),
        sa.Column("source_quality", sa.String(length=40), nullable=True),
        sa.Column("raw", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("ts_code", "trade_time", "provider", "klt"),
    )
    op.execute(
        """
        SELECT create_hypertable(
            'ts_stock_fund_flow_minutes',
            'trade_time',
            if_not_exists => TRUE,
            migrate_data => TRUE
        )
        """
    )
    op.create_index("idx_ts_stock_fund_flow_minutes_date", "ts_stock_fund_flow_minutes", ["trade_date", "klt"])
    op.create_index("idx_ts_stock_fund_flow_minutes_code", "ts_stock_fund_flow_minutes", ["ts_code", "trade_time"])


def downgrade() -> None:
    op.drop_index("idx_ts_stock_fund_flow_minutes_code", table_name="ts_stock_fund_flow_minutes")
    op.drop_index("idx_ts_stock_fund_flow_minutes_date", table_name="ts_stock_fund_flow_minutes")
    op.drop_table("ts_stock_fund_flow_minutes")
