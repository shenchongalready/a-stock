"""Add the rebuildable attribution market-return primitive.

Revision ID: 20260722_113
Revises: 20260722_112
Create Date: 2026-07-22

``attribution_market_returns`` is derived entirely from ``daily_returns`` and the
SSE trading calendar.  It is therefore rebuildable: downgrade drops only this
derived table and does not remove any source/business fact.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision: str = "20260722_113"
down_revision: str | None = "20260722_112"
branch_labels: str | None = None
depends_on: str | None = None


_QUERY_VERSION = "attribution_market_returns_v1"


def upgrade() -> None:
    op.create_table(
        "attribution_market_returns",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("prior_trade_date", sa.Date(), nullable=False),
        sa.Column("market_ret", sa.Float(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("query_version", sa.String(length=64), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("sample_count > 0", name="ck_attribution_market_returns_sample_count"),
        sa.CheckConstraint(
            "prior_trade_date < trade_date",
            name="ck_attribution_market_returns_prior_date",
        ),
        sa.PrimaryKeyConstraint("trade_date"),
    )
    op.execute(
        f"""
        INSERT INTO attribution_market_returns (
            trade_date,
            prior_trade_date,
            market_ret,
            sample_count,
            query_version,
            updated_at
        )
        WITH open_days AS (
            SELECT
                cal_date::date AS trade_date,
                LAG(cal_date::date) OVER (ORDER BY cal_date) AS prior_trade_date
            FROM trade_calendar
            WHERE exchange = 'SSE'
              AND CAST(is_open AS text) IN ('1', 't', 'true')
        ),
        eligible AS (
            SELECT
                open_day.trade_date,
                open_day.prior_trade_date,
                current_row.ret::double precision AS ret,
                current_row.total_mv::double precision AS total_mv
            FROM open_days open_day
            JOIN daily_returns current_row
              ON current_row.trade_date = open_day.trade_date
            JOIN daily_returns prior_row
              ON prior_row.ts_code = current_row.ts_code
             AND prior_row.trade_date = open_day.prior_trade_date
            WHERE open_day.prior_trade_date IS NOT NULL
              AND current_row.ret IS NOT NULL
              AND current_row.total_mv IS NOT NULL
              AND current_row.total_mv > 0
        )
        SELECT
            trade_date,
            prior_trade_date,
            SUM(ret * total_mv) / NULLIF(SUM(total_mv), 0) AS market_ret,
            COUNT(*)::integer AS sample_count,
            '{_QUERY_VERSION}' AS query_version,
            now() AS updated_at
        FROM eligible
        GROUP BY trade_date, prior_trade_date
        HAVING COUNT(*) > 0
        """
    )
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM attribution_market_returns materialized
                LEFT JOIN (
                    SELECT
                        cal_date::date AS trade_date,
                        LAG(cal_date::date) OVER (ORDER BY cal_date) AS prior_trade_date
                    FROM trade_calendar
                    WHERE exchange = 'SSE'
                      AND CAST(is_open AS text) IN ('1', 't', 'true')
                ) expected USING (trade_date)
                WHERE expected.prior_trade_date IS DISTINCT FROM materialized.prior_trade_date
                   OR materialized.sample_count <= 0
                   OR materialized.query_version <> '{_QUERY_VERSION}'
            ) THEN
                RAISE EXCEPTION 'invalid attribution_market_returns backfill';
            END IF;
        END
        $$
        """
    )
    op.execute("ANALYZE attribution_market_returns")


def downgrade() -> None:
    """Drop only the rebuildable derived primitive; source facts remain intact."""

    op.drop_table("attribution_market_returns")
