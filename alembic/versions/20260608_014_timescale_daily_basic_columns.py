"""Extend Timescale daily_basic columns for DB-002F cutover."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260608_014"
down_revision = "20260608_013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ts_daily_basic", sa.Column("close", sa.Numeric(20, 4), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("turnover_rate_f", sa.Numeric(20, 8), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("volume_ratio", sa.Numeric(20, 8), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("pe", sa.Numeric(20, 8), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("ps", sa.Numeric(20, 8), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("dv_ratio", sa.Numeric(20, 8), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("dv_ttm", sa.Numeric(20, 8), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("total_share", sa.Numeric(24, 4), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("float_share", sa.Numeric(24, 4), nullable=True))
    op.add_column("ts_daily_basic", sa.Column("free_share", sa.Numeric(24, 4), nullable=True))


def downgrade() -> None:
    op.drop_column("ts_daily_basic", "free_share")
    op.drop_column("ts_daily_basic", "float_share")
    op.drop_column("ts_daily_basic", "total_share")
    op.drop_column("ts_daily_basic", "dv_ttm")
    op.drop_column("ts_daily_basic", "dv_ratio")
    op.drop_column("ts_daily_basic", "ps")
    op.drop_column("ts_daily_basic", "pe")
    op.drop_column("ts_daily_basic", "volume_ratio")
    op.drop_column("ts_daily_basic", "turnover_rate_f")
    op.drop_column("ts_daily_basic", "close")
