"""Add Timescale lifecycle policies and a daily fund-flow continuous aggregate.

Revision ID: 20260617_051
Revises: 20260617_050
Create Date: 2026-06-17
"""

from __future__ import annotations

from alembic import op


revision = "20260617_051"
down_revision = "20260617_050"
branch_labels = None
depends_on = None


COMPRESSION_TABLES = (
    "ts_stock_fund_flow_minutes",
    "ts_ths_hot_stocks",
    "ts_stock_fund_flows",
    "ts_factor_snapshots",
    "ts_daily_quotes",
    "ts_daily_basic",
    "ts_adj_factors",
    "ts_fund_daily",
    "ts_event_returns",
)


def upgrade() -> None:
    for table in COMPRESSION_TABLES:
        op.execute(f"ALTER TABLE {table} SET (timescaledb.compress)")
        op.execute(f"SELECT add_compression_policy('{table}', INTERVAL '7 days', if_not_exists => TRUE)")

    op.execute(
        "SELECT add_retention_policy('ts_stock_fund_flow_minutes', INTERVAL '6 months', if_not_exists => TRUE)"
    )
    op.execute("SELECT add_retention_policy('ts_ths_hot_stocks', INTERVAL '6 months', if_not_exists => TRUE)")
    op.execute("SELECT add_retention_policy('ts_event_returns', INTERVAL '3 years', if_not_exists => TRUE)")

    op.execute(
        """
        CREATE MATERIALIZED VIEW IF NOT EXISTS ts_stock_fund_flow_minutes_daily_cagg
        WITH (timescaledb.continuous) AS
        SELECT
            time_bucket(INTERVAL '1 day', trade_time) AS bucket,
            COUNT(*)::bigint AS rows,
            COUNT(DISTINCT ts_code)::bigint AS distinct_entities,
            MIN(trade_time) AS earliest,
            MAX(trade_time) AS latest
        FROM ts_stock_fund_flow_minutes
        GROUP BY bucket
        WITH NO DATA
        """
    )
    op.execute(
        """
        SELECT add_continuous_aggregate_policy(
            'ts_stock_fund_flow_minutes_daily_cagg',
            start_offset => INTERVAL '6 months',
            end_offset => INTERVAL '1 minute',
            schedule_interval => INTERVAL '1 hour',
            if_not_exists => TRUE
        )
        """
    )


def downgrade() -> None:
    op.execute(
        "SELECT remove_continuous_aggregate_policy('ts_stock_fund_flow_minutes_daily_cagg', if_exists => TRUE)"
    )
    op.execute("DROP MATERIALIZED VIEW IF EXISTS ts_stock_fund_flow_minutes_daily_cagg")

    op.execute("SELECT remove_retention_policy('ts_event_returns', if_exists => TRUE)")
    op.execute("SELECT remove_retention_policy('ts_ths_hot_stocks', if_exists => TRUE)")
    op.execute("SELECT remove_retention_policy('ts_stock_fund_flow_minutes', if_exists => TRUE)")

    for table in COMPRESSION_TABLES:
        op.execute(f"SELECT remove_compression_policy('{table}', if_exists => TRUE)")
