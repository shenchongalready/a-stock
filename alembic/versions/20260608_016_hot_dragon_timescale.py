"""Add Timescale hot-list and dragon-tiger facts for DB-002F."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_016"
down_revision = "20260608_015"
branch_labels = None
depends_on = None

JSONB_EMPTY = sa.text("'{}'::jsonb")
JSONB_ARRAY_EMPTY = sa.text("'[]'::jsonb")


def _create_hypertable(table_name: str, time_column: str) -> None:
    op.execute(
        f"""
        SELECT create_hypertable(
            '{table_name}',
            '{time_column}',
            if_not_exists => TRUE,
            migrate_data => TRUE
        )
        """
    )


def upgrade() -> None:
    op.create_table(
        "ts_ths_hot_stocks",
        sa.Column("snapshot_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("hot_type", sa.String(length=20), nullable=False),
        sa.Column("list_type", sa.String(length=20), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False, server_default="ths"),
        sa.Column("rank_order", sa.Integer(), nullable=True),
        sa.Column("code", sa.String(length=16), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=True),
        sa.Column("market_flag", sa.Integer(), nullable=True),
        sa.Column("hot_score", sa.Numeric(24, 4), nullable=True),
        sa.Column("pct_chg", sa.Numeric(20, 8), nullable=True),
        sa.Column("hot_rank_chg", sa.Integer(), nullable=True),
        sa.Column("popularity_tag", sa.String(length=120), nullable=True),
        sa.Column("concept_tags", postgresql.JSONB(), nullable=False, server_default=JSONB_ARRAY_EMPTY),
        sa.Column("analyse_title", sa.Text(), nullable=True),
        sa.Column("analyse", sa.Text(), nullable=True),
        sa.Column("raw", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("snapshot_time", "ts_code", "hot_type", "list_type"),
    )
    _create_hypertable("ts_ths_hot_stocks", "snapshot_time")
    op.create_index("idx_ts_ths_hot_stocks_trade_date", "ts_ths_hot_stocks", ["trade_date", "hot_type", "list_type"])
    op.create_index("idx_ts_ths_hot_stocks_code", "ts_ths_hot_stocks", ["ts_code", "snapshot_time"])

    op.create_table(
        "ts_dragon_tiger_details",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("reason_key", sa.String(length=160), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False, server_default="eastmoney"),
        sa.Column("name", sa.String(length=120), nullable=True),
        sa.Column("close", sa.Numeric(20, 4), nullable=True),
        sa.Column("pct_chg", sa.Numeric(20, 8), nullable=True),
        sa.Column("net_buy_amt", sa.Numeric(24, 4), nullable=True),
        sa.Column("buy_amt", sa.Numeric(24, 4), nullable=True),
        sa.Column("sell_amt", sa.Numeric(24, 4), nullable=True),
        sa.Column("turnover", sa.Numeric(20, 8), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("raw", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("trade_date", "ts_code", "reason_key", "provider"),
    )
    _create_hypertable("ts_dragon_tiger_details", "trade_date")
    op.create_index("idx_ts_dragon_tiger_code", "ts_dragon_tiger_details", ["ts_code", "trade_date"])
    op.create_index("idx_ts_dragon_tiger_provider", "ts_dragon_tiger_details", ["provider", "trade_date"])


def downgrade() -> None:
    op.drop_index("idx_ts_dragon_tiger_provider", table_name="ts_dragon_tiger_details")
    op.drop_index("idx_ts_dragon_tiger_code", table_name="ts_dragon_tiger_details")
    op.drop_table("ts_dragon_tiger_details")
    op.drop_index("idx_ts_ths_hot_stocks_code", table_name="ts_ths_hot_stocks")
    op.drop_index("idx_ts_ths_hot_stocks_trade_date", table_name="ts_ths_hot_stocks")
    op.drop_table("ts_ths_hot_stocks")
