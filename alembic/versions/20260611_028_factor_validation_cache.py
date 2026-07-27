"""PERF factor validation daily stats cache."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260611_028"
down_revision = "20260610_027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "factor_validation_daily_stats",
        sa.Column("factor", sa.String(length=80), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("window_days", sa.Integer(), nullable=False),
        sa.Column("quantiles", sa.Integer(), nullable=False),
        sa.Column("min_samples_per_date", sa.Integer(), nullable=False),
        sa.Column("data_latest_date", sa.Date(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("samples", sa.Integer(), nullable=False),
        sa.Column("ic", sa.Float(), nullable=True),
        sa.Column("rank_ic", sa.Float(), nullable=True),
        sa.Column("top_return", sa.Float(), nullable=True),
        sa.Column("bottom_return", sa.Float(), nullable=True),
        sa.Column("spread", sa.Float(), nullable=True),
        sa.Column("query_version", sa.String(length=40), nullable=False, server_default="v1"),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint(
            "factor",
            "horizon_days",
            "window_days",
            "quantiles",
            "min_samples_per_date",
            "data_latest_date",
            "trade_date",
            name="pk_factor_validation_daily_stats",
        ),
    )
    op.create_index(
        "idx_factor_validation_cache_lookup",
        "factor_validation_daily_stats",
        ["factor", "horizon_days", "window_days", "data_latest_date"],
    )
    op.create_index(
        "idx_factor_validation_cache_generated",
        "factor_validation_daily_stats",
        ["generated_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_factor_validation_cache_generated", table_name="factor_validation_daily_stats")
    op.drop_index("idx_factor_validation_cache_lookup", table_name="factor_validation_daily_stats")
    op.drop_table("factor_validation_daily_stats")
