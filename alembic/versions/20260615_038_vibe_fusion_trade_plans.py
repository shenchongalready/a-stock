"""VIBE-FUSION B1 trade plans."""

from __future__ import annotations

from alembic import op


revision = "20260615_038"
down_revision = "20260611_037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS trade_plans_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS trade_plans (
            id BIGINT PRIMARY KEY DEFAULT nextval('trade_plans_id_seq'),
            family_id BIGINT,
            user_id BIGINT,
            account_id BIGINT,
            portfolio_id BIGINT,
            ts_code VARCHAR NOT NULL,
            stock_name VARCHAR,
            direction VARCHAR NOT NULL,
            source_report_id BIGINT,
            source_recommendation_id BIGINT,
            audit_id VARCHAR,
            external_audit_id VARCHAR,
            citations JSON,
            confidence DECIMAL(4,3),
            plan_price DECIMAL(20,4),
            position_pct DECIMAL(20,8), -- 计划仓位占比(0–1 小数)
            position_shares DECIMAL(20,4),
            stop_loss_price DECIMAL(20,4),
            take_profit_price DECIMAL(20,4),
            valid_until DATE,
            rationale VARCHAR,
            status VARCHAR NOT NULL DEFAULT 'DRAFT',
            linked_trade_id BIGINT,
            filled_at TIMESTAMP,
            filled_price DECIMAL(20,4),
            realized_pnl DECIMAL(20,4),
            realized_pnl_ratio DECIMAL(20,8),
            evaluated_at TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_trade_plans_portfolio_status ON trade_plans(portfolio_id, status)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_trade_plans_ts_code ON trade_plans(ts_code, status)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_trade_plans_report ON trade_plans(source_report_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_trade_plans_report")
    op.execute("DROP INDEX IF EXISTS idx_trade_plans_ts_code")
    op.execute("DROP INDEX IF EXISTS idx_trade_plans_portfolio_status")
    op.execute("DROP TABLE IF EXISTS trade_plans")
    op.execute("DROP SEQUENCE IF EXISTS trade_plans_id_seq")
