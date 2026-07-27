"""Add PostgreSQL fundamental statement tables.

DB-002H retires DuckDB from runtime reads/writes. These tables provide the
PostgreSQL target for financial indicators and the three core statements.
"""

from __future__ import annotations

from alembic import op


revision = "20260609_020"
down_revision = "20260608_019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS financial_indicators (
            ts_code VARCHAR NOT NULL,
            end_date DATE NOT NULL,
            ann_date DATE,
            report_type VARCHAR,
            roe NUMERIC(20, 8),
            grossprofit_margin NUMERIC(20, 8),
            netprofit_margin NUMERIC(20, 8),
            debt_to_assets NUMERIC(20, 8),
            current_ratio NUMERIC(20, 8),
            quick_ratio NUMERIC(20, 8),
            eps NUMERIC(20, 8),
            bps NUMERIC(20, 8),
            ocfps NUMERIC(20, 8),
            created_at TIMESTAMP NOT NULL DEFAULT now(),
            updated_at TIMESTAMP NOT NULL DEFAULT now(),
            PRIMARY KEY(ts_code, end_date)
        );

        CREATE TABLE IF NOT EXISTS income_statements (
            ts_code VARCHAR NOT NULL,
            end_date DATE NOT NULL,
            ann_date DATE,
            report_type VARCHAR,
            total_revenue NUMERIC(28, 4),
            revenue NUMERIC(28, 4),
            operate_profit NUMERIC(28, 4),
            total_profit NUMERIC(28, 4),
            n_income NUMERIC(28, 4),
            n_income_attr_p NUMERIC(28, 4),
            created_at TIMESTAMP NOT NULL DEFAULT now(),
            updated_at TIMESTAMP NOT NULL DEFAULT now(),
            PRIMARY KEY(ts_code, end_date)
        );

        CREATE TABLE IF NOT EXISTS balance_sheets (
            ts_code VARCHAR NOT NULL,
            end_date DATE NOT NULL,
            ann_date DATE,
            report_type VARCHAR,
            total_assets NUMERIC(28, 4),
            total_liab NUMERIC(28, 4),
            total_hldr_eqy_inc_min_int NUMERIC(28, 4),
            money_cap NUMERIC(28, 4),
            accounts_receiv NUMERIC(28, 4),
            inventories NUMERIC(28, 4),
            created_at TIMESTAMP NOT NULL DEFAULT now(),
            updated_at TIMESTAMP NOT NULL DEFAULT now(),
            PRIMARY KEY(ts_code, end_date)
        );

        CREATE TABLE IF NOT EXISTS cashflow_statements (
            ts_code VARCHAR NOT NULL,
            end_date DATE NOT NULL,
            ann_date DATE,
            report_type VARCHAR,
            n_cashflow_act NUMERIC(28, 4),
            n_cashflow_inv_act NUMERIC(28, 4),
            n_cash_flows_fnc_act NUMERIC(28, 4),
            c_fr_sale_sg NUMERIC(28, 4),
            free_cashflow NUMERIC(28, 4),
            created_at TIMESTAMP NOT NULL DEFAULT now(),
            updated_at TIMESTAMP NOT NULL DEFAULT now(),
            PRIMARY KEY(ts_code, end_date)
        );

        CREATE INDEX IF NOT EXISTS idx_financial_indicators_ts_end
            ON financial_indicators(ts_code, end_date DESC);
        CREATE INDEX IF NOT EXISTS idx_income_statements_ts_end
            ON income_statements(ts_code, end_date DESC);
        CREATE INDEX IF NOT EXISTS idx_balance_sheets_ts_end
            ON balance_sheets(ts_code, end_date DESC);
        CREATE INDEX IF NOT EXISTS idx_cashflow_statements_ts_end
            ON cashflow_statements(ts_code, end_date DESC);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS cashflow_statements;
        DROP TABLE IF EXISTS balance_sheets;
        DROP TABLE IF EXISTS income_statements;
        DROP TABLE IF EXISTS financial_indicators;
        """
    )
