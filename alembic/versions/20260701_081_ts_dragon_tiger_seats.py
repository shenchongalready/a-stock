"""⑲ ts_dragon_tiger_seats — 龙虎榜席位明细(营业部/机构席位买卖)。

汇总榜(ts_dragon_tiger_details)无席位;席位走东财 RPT_BILLBOARD_DAILYDETAILSBUY/SELL 按 (code,date) 查。
支持个股席位查 + 游资追踪(list_appearances_by_desk 跨股跨日)。plain table,基数小(每股每日 ≤10 席位×2 side)。

Revision ID: 20260701_081
Revises: 20260701_080
Create Date: 2026-07-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260701_081"
down_revision = "20260701_080"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ts_dragon_tiger_seats",
        sa.Column("ts_code", sa.Text(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("side", sa.Text(), nullable=False),  # buy / sell
        sa.Column("seat_rank", sa.Integer(), nullable=False),  # 1..N(按买/卖额降序)
        sa.Column("seat_name", sa.Text(), nullable=True),  # 营业部/机构席位名
        sa.Column("buy_amt", sa.Numeric(20, 4), nullable=True),  # 元
        sa.Column("sell_amt", sa.Numeric(20, 4), nullable=True),
        sa.Column("net", sa.Numeric(20, 4), nullable=True),
        sa.Column("is_institution", sa.Boolean(), nullable=True),  # OPERATEDEPT_CODE="0"→机构专用
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("ts_code", "trade_date", "side", "seat_rank"),
    )
    op.create_index("ix_ts_dragon_tiger_seats_date", "ts_dragon_tiger_seats", ["trade_date"])
    # 游资追踪:按席位名跨股跨日翻查(list_appearances_by_desk)。
    op.create_index("ix_ts_dragon_tiger_seats_name", "ts_dragon_tiger_seats", ["seat_name", "trade_date"])


def downgrade() -> None:
    op.drop_index("ix_ts_dragon_tiger_seats_name", table_name="ts_dragon_tiger_seats")
    op.drop_index("ix_ts_dragon_tiger_seats_date", table_name="ts_dragon_tiger_seats")
    op.drop_table("ts_dragon_tiger_seats")
