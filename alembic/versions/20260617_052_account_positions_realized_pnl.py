"""Persist realized PnL on account positions.

Revision ID: 20260617_052
Revises: 20260617_051
Create Date: 2026-06-17
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260617_052"
down_revision = "20260617_051"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "account_positions",
        sa.Column(
            "realized_pnl",
            sa.Numeric(20, 4),
            nullable=False,
            server_default="0",
            comment="累计已实现盈亏,由账户交易回放按含费税均价口径计算",
        ),
    )


def downgrade() -> None:
    op.drop_column("account_positions", "realized_pnl")
