"""Add Timescale backtest facts and lightweight policies for DB-002F/G."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_018"
down_revision = "20260608_017"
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


def _apply_compression_policy(table_name: str, segment_by: str, compress_after: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM timescaledb_information.hypertables
                WHERE hypertable_name = '{table_name}'
            ) THEN
                BEGIN
                    EXECUTE 'ALTER TABLE {table_name} SET (
                        timescaledb.compress,
                        timescaledb.compress_segmentby = ''{segment_by}''
                    )';
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'skip compression config for {table_name}: %', SQLERRM;
                END;

                BEGIN
                    PERFORM add_compression_policy(
                        '{table_name}',
                        INTERVAL '{compress_after}',
                        if_not_exists => TRUE
                    );
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'skip compression policy for {table_name}: %', SQLERRM;
                END;
            END IF;
        END $$;
        """
    )


def _apply_retention_policy(table_name: str, drop_after: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM timescaledb_information.hypertables
                WHERE hypertable_name = '{table_name}'
            ) THEN
                BEGIN
                    PERFORM add_retention_policy(
                        '{table_name}',
                        INTERVAL '{drop_after}',
                        if_not_exists => TRUE
                    );
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'skip retention policy for {table_name}: %', SQLERRM;
                END;
            END IF;
        END $$;
        """
    )


def _create_minute_fund_flow_daily_cagg() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = 'ts_stock_fund_flow_minutes'
            ) THEN
                BEGIN
                    EXECUTE $cagg$
                        CREATE MATERIALIZED VIEW IF NOT EXISTS ts_stock_fund_flow_minute_daily
                        WITH (timescaledb.continuous) AS
                        SELECT
                            time_bucket('1 day', trade_time) AS bucket,
                            ts_code,
                            provider,
                            klt,
                            COUNT(*) AS samples,
                            AVG(main_net) AS avg_main_net,
                            AVG(super_big_net) AS avg_super_big_net,
                            SUM(main_net) AS sum_main_net,
                            SUM(super_big_net) AS sum_super_big_net,
                            MAX(trade_time) AS latest_trade_time
                        FROM ts_stock_fund_flow_minutes
                        GROUP BY bucket, ts_code, provider, klt
                        WITH NO DATA
                    $cagg$;
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'skip continuous aggregate ts_stock_fund_flow_minute_daily: %', SQLERRM;
                END;

                BEGIN
                    PERFORM add_continuous_aggregate_policy(
                        'ts_stock_fund_flow_minute_daily',
                        start_offset => INTERVAL '30 days',
                        end_offset => INTERVAL '1 minute',
                        schedule_interval => INTERVAL '30 minutes',
                        if_not_exists => TRUE
                    );
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'skip cagg refresh policy ts_stock_fund_flow_minute_daily: %', SQLERRM;
                END;
            END IF;
        END $$;
        """
    )


def upgrade() -> None:
    op.create_table(
        "ts_backtest_runs",
        sa.Column("run_id", sa.String(length=96), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("strategy", sa.String(length=40), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("samples", sa.Integer(), nullable=True),
        sa.Column("trades", sa.Integer(), nullable=True),
        sa.Column("wins", sa.Integer(), nullable=True),
        sa.Column("win_rate", sa.Numeric(20, 8), nullable=True),
        sa.Column("total_return", sa.Numeric(20, 8), nullable=True),
        sa.Column("annual_return", sa.Numeric(20, 8), nullable=True),
        sa.Column("max_drawdown", sa.Numeric(20, 8), nullable=True),
        sa.Column("sharpe", sa.Numeric(20, 8), nullable=True),
        sa.Column("final_equity", sa.Numeric(20, 8), nullable=True),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("run_id", "run_at"),
    )
    _create_hypertable("ts_backtest_runs", "run_at")
    op.create_index("idx_ts_backtest_runs_stock", "ts_backtest_runs", ["ts_code", "strategy", "run_at"])

    op.create_table(
        "ts_backtest_equity_points",
        sa.Column("run_id", sa.String(length=96), nullable=False),
        sa.Column("point_date", sa.Date(), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("strategy", sa.String(length=40), nullable=False),
        sa.Column("equity", sa.Numeric(20, 8), nullable=True),
        sa.Column("drawdown", sa.Numeric(20, 8), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("run_id", "point_date"),
    )
    _create_hypertable("ts_backtest_equity_points", "point_date")
    op.create_index("idx_ts_backtest_equity_stock", "ts_backtest_equity_points", ["ts_code", "strategy", "point_date"])

    op.create_table(
        "timescale_policy_registry",
        sa.Column("policy_key", sa.String(length=160), primary_key=True),
        sa.Column("policy_type", sa.String(length=40), nullable=False),
        sa.Column("target_name", sa.String(length=160), nullable=False),
        sa.Column("settings", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="configured"),
        sa.Column("notes", postgresql.JSONB(), nullable=False, server_default=JSONB_ARRAY_EMPTY),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    for table_name, segment_by, compress_after in [
        ("ts_daily_quotes", "ts_code", "180 days"),
        ("ts_daily_basic", "ts_code", "180 days"),
        ("ts_adj_factors", "ts_code", "365 days"),
        ("ts_stock_fund_flows", "ts_code,provider,frequency", "90 days"),
        ("ts_stock_fund_flow_minutes", "ts_code,provider,klt", "7 days"),
        ("ts_ths_hot_stocks", "ts_code,hot_type,list_type", "30 days"),
        ("ts_dragon_tiger_details", "ts_code,provider", "180 days"),
        ("ts_factor_snapshots", "ts_code,factor_name", "180 days"),
        ("ts_event_returns", "ts_code,horizon_days", "180 days"),
        ("ts_backtest_runs", "ts_code,strategy", "180 days"),
        ("ts_backtest_equity_points", "ts_code,strategy", "180 days"),
    ]:
        _apply_compression_policy(table_name, segment_by, compress_after)
        op.execute(
            sa.text(
                """
                INSERT INTO timescale_policy_registry (policy_key, policy_type, target_name, settings)
                VALUES (:policy_key, 'compression', :target_name, CAST(:settings AS jsonb))
                ON CONFLICT (policy_key) DO UPDATE SET
                    settings = EXCLUDED.settings,
                    updated_at = now()
                """
            ).bindparams(
                policy_key=f"compression:{table_name}",
                target_name=table_name,
                settings=f'{{"segment_by": "{segment_by}", "compress_after": "{compress_after}"}}',
            )
        )

    for table_name, drop_after in [
        ("ts_stock_fund_flow_minutes", "370 days"),
        ("ts_ths_hot_stocks", "3 years"),
    ]:
        _apply_retention_policy(table_name, drop_after)
        op.execute(
            sa.text(
                """
                INSERT INTO timescale_policy_registry (policy_key, policy_type, target_name, settings)
                VALUES (:policy_key, 'retention', :target_name, CAST(:settings AS jsonb))
                ON CONFLICT (policy_key) DO UPDATE SET
                    settings = EXCLUDED.settings,
                    updated_at = now()
                """
            ).bindparams(
                policy_key=f"retention:{table_name}",
                target_name=table_name,
                settings=f'{{"drop_after": "{drop_after}"}}',
            )
        )

    _create_minute_fund_flow_daily_cagg()
    op.execute(
        """
        INSERT INTO timescale_policy_registry (policy_key, policy_type, target_name, settings)
        VALUES (
            'continuous_aggregate:ts_stock_fund_flow_minute_daily',
            'continuous_aggregate',
            'ts_stock_fund_flow_minute_daily',
            '{"source": "ts_stock_fund_flow_minutes", "bucket": "1 day"}'::jsonb
        )
        ON CONFLICT (policy_key) DO UPDATE SET
            settings = EXCLUDED.settings,
            updated_at = now()
        """
    )


def downgrade() -> None:
    op.execute("DROP MATERIALIZED VIEW IF EXISTS ts_stock_fund_flow_minute_daily")
    op.drop_table("timescale_policy_registry")
    op.drop_index("idx_ts_backtest_equity_stock", table_name="ts_backtest_equity_points")
    op.drop_table("ts_backtest_equity_points")
    op.drop_index("idx_ts_backtest_runs_stock", table_name="ts_backtest_runs")
    op.drop_table("ts_backtest_runs")
