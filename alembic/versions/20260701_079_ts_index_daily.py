"""⑳ ts_index_daily — 指数日线(benchmark 回测历史 + 今日页 spark)。

benchmark 回测(_benchmark_curve)与今日页 spark(list_daily_quotes)需要指数(000300.SH 等)历史日线,而
``ts_daily_quotes`` 只装个股(Tushare)、指数码取不到 → benchmark 一直空。指数走**腾讯 fqkline**(不封 IP、
与已集成 realtime qt.gtimg.cn 同源族);**无 amount/无复权列**(指数本不复权、benchmark 只需 close 归一)。

Plain table(非 hypertable):基数极小(8 只 benchmark × ~数千日),PK + trade_date 索引足够点/区间读;
盘后调度 job_postmarket_index_daily_sync 取当日 bar upsert 保鲜。

Revision ID: 20260701_079
Revises: 20260628_078
Create Date: 2026-07-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260701_079"
down_revision = "20260628_078"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ts_index_daily",
        sa.Column("ts_code", sa.Text(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(20, 4), nullable=True),
        sa.Column("high", sa.Numeric(20, 4), nullable=True),
        sa.Column("low", sa.Numeric(20, 4), nullable=True),
        sa.Column("close", sa.Numeric(20, 4), nullable=True),
        sa.Column("volume", sa.Numeric(20, 4), nullable=True),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("ts_code", "trade_date"),
    )
    # benchmark 任意区间读按 trade_date 过滤;spark 按 ts_code+trade_date DESC 走 PK。
    op.create_index("ix_ts_index_daily_trade_date", "ts_index_daily", ["trade_date"])


def downgrade() -> None:
    op.drop_index("ix_ts_index_daily_trade_date", table_name="ts_index_daily")
    op.drop_table("ts_index_daily")
