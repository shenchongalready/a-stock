"""涨停池盘后归档表(裁定包 2026-07-09·批准现在做:归档表晚一天=历史永久缺一天)。

- 承接 eastmoney_zt_pool_service 三池(zt 涨停/zb 炸板/yesterday 昨日涨停今日表现)的
  on-demand 行 shape,盘后 job 每交易日归档一次;幂等键 (trade_date, tier, ts_code)。
- degraded 池(源挂/tc>0 但 pool 空)不落行(诚实:不写假空日)。
- 建表级·apply 归 Codex。

Revision ID: 20260709_092
Revises: 20260708_091
Create Date: 2026-07-09
"""

from __future__ import annotations

from alembic import op


revision = "20260709_092"
down_revision = "20260708_091"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ts_zt_pool (
            id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            trade_date DATE NOT NULL,
            tier VARCHAR(12) NOT NULL,
            ts_code VARCHAR(24) NOT NULL,
            name VARCHAR(80),
            price DOUBLE PRECISION,
            limit_up_price DOUBLE PRECISION,
            pct DOUBLE PRECISION,
            limit_days INTEGER,
            first_seal VARCHAR(12),
            last_seal VARCHAR(12),
            seal_fund DOUBLE PRECISION,
            break_times INTEGER,
            turnover DOUBLE PRECISION,
            industry VARCHAR(80),
            zt_stat VARCHAR(40),
            float_mv DOUBLE PRECISION,
            source VARCHAR(40),
            archived_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (trade_date, tier, ts_code)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_ts_zt_pool_date ON ts_zt_pool (trade_date, tier)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ts_zt_pool")
