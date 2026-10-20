"""Put Timescale heavy policies into safe/manual mode.

Revision 018 registered automatic compression/retention jobs. On a freshly
backfilled local database these jobs can immediately take relation locks and
block normal reads. Keep the policy registry as the desired plan, but remove
automatic jobs until a maintenance-window runner is introduced.
"""

from __future__ import annotations

from alembic import op


revision = "20260608_019"
down_revision = "20260608_018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            target_table text;
        BEGIN
            FOREACH target_table IN ARRAY ARRAY[
                'ts_daily_quotes',
                'ts_daily_basic',
                'ts_adj_factors',
                'ts_stock_fund_flows',
                'ts_stock_fund_flow_minutes',
                'ts_ths_hot_stocks',
                'ts_dragon_tiger_details',
                'ts_factor_snapshots',
                'ts_event_returns',
                'ts_backtest_runs',
                'ts_backtest_equity_points'
            ]
            LOOP
                BEGIN
                    PERFORM remove_compression_policy(target_table, if_exists => TRUE);
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'skip remove compression policy for %: %', target_table, SQLERRM;
                END;

                BEGIN
                    PERFORM remove_retention_policy(target_table, if_exists => TRUE);
                EXCEPTION WHEN OTHERS THEN
                    RAISE NOTICE 'skip remove retention policy for %: %', target_table, SQLERRM;
                END;
            END LOOP;

            BEGIN
                PERFORM remove_continuous_aggregate_policy('ts_stock_fund_flow_minute_daily', if_exists => TRUE);
            EXCEPTION WHEN OTHERS THEN
                RAISE NOTICE 'skip remove cagg policy ts_stock_fund_flow_minute_daily: %', SQLERRM;
            END;
        END $$;
        """
    )
    op.execute(
        """
        UPDATE timescale_policy_registry
        SET status = 'manual_pending',
            notes = notes || '["automatic Timescale jobs disabled by 20260608_019; run during maintenance window"]'::jsonb,
            updated_at = now()
        WHERE policy_type IN ('compression', 'retention', 'continuous_aggregate')
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE timescale_policy_registry
        SET status = 'configured',
            updated_at = now()
        WHERE policy_type IN ('compression', 'retention', 'continuous_aggregate')
        """
    )
