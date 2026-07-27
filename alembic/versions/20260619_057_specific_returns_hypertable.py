"""Add persisted specific returns hypertable.

Revision ID: 20260619_057
Revises: 20260619_056
Create Date: 2026-06-19
"""

from __future__ import annotations

from alembic import op


revision = "20260619_057"
down_revision = "20260619_056"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS specific_returns (
            trade_date DATE NOT NULL,
            ts_code VARCHAR(24) NOT NULL,
            specific_return DOUBLE PRECISION NOT NULL,
            predicted_return DOUBLE PRECISION,
            excess_return DOUBLE PRECISION,
            industry_code VARCHAR(32),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (trade_date, ts_code)
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_specific_returns_ts_date
        ON specific_returns(ts_code, trade_date)
        """
    )
    op.execute(
        """
        COMMENT ON TABLE specific_returns IS
        'Frozen RM specific returns u: qfq excess_ret minus t-1 exposures times persisted t factor returns; missing style exposures contribute zero.'
        """
    )
    op.execute("SELECT create_hypertable('specific_returns', 'trade_date', if_not_exists => TRUE)")
    op.execute("ALTER TABLE specific_returns SET (timescaledb.compress)")
    op.execute("SELECT add_compression_policy('specific_returns', INTERVAL '7 days', if_not_exists => TRUE)")


def downgrade() -> None:
    op.execute("SELECT remove_compression_policy('specific_returns', if_exists => TRUE)")
    op.execute("DROP INDEX IF EXISTS idx_specific_returns_ts_date")
    op.execute("DROP TABLE IF EXISTS specific_returns")
