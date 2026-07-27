"""Add risk model Timescale tables.

Revision ID: 20260618_055
Revises: 20260617_054
Create Date: 2026-06-18
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260618_055"
down_revision = "20260617_054"
branch_labels = None
depends_on = None


TABLES = ("factor_exposures", "factor_returns", "factor_covariance", "specific_risk")


def upgrade() -> None:
    op.create_table(
        "factor_exposures",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("factor", sa.String(length=80), nullable=False),
        sa.Column("value", sa.Double(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("trade_date", "ts_code", "factor", name="pk_factor_exposures"),
    )
    op.create_index("idx_factor_exposures_ts_factor_date", "factor_exposures", ["ts_code", "factor", "trade_date"])

    op.create_table(
        "factor_returns",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("factor", sa.String(length=120), nullable=False),
        sa.Column("ret", sa.Double(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("trade_date", "factor", name="pk_factor_returns"),
    )
    op.create_index("idx_factor_returns_factor_date", "factor_returns", ["factor", "trade_date"])

    op.create_table(
        "factor_covariance",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("factor_i", sa.String(length=120), nullable=False),
        sa.Column("factor_j", sa.String(length=120), nullable=False),
        sa.Column("cov", sa.Double(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("trade_date", "factor_i", "factor_j", name="pk_factor_covariance"),
    )
    op.create_index("idx_factor_covariance_factor_date", "factor_covariance", ["factor_i", "factor_j", "trade_date"])

    op.create_table(
        "specific_risk",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("var", sa.Double(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("trade_date", "ts_code", name="pk_specific_risk"),
    )
    op.create_index("idx_specific_risk_ts_date", "specific_risk", ["ts_code", "trade_date"])

    for table in TABLES:
        op.execute(f"SELECT create_hypertable('{table}', 'trade_date', if_not_exists => TRUE)")
        op.execute(f"ALTER TABLE {table} SET (timescaledb.compress)")
        op.execute(f"SELECT add_compression_policy('{table}', INTERVAL '7 days', if_not_exists => TRUE)")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"SELECT remove_compression_policy('{table}', if_exists => TRUE)")
    op.drop_index("idx_specific_risk_ts_date", table_name="specific_risk")
    op.drop_table("specific_risk")
    op.drop_index("idx_factor_covariance_factor_date", table_name="factor_covariance")
    op.drop_table("factor_covariance")
    op.drop_index("idx_factor_returns_factor_date", table_name="factor_returns")
    op.drop_table("factor_returns")
    op.drop_index("idx_factor_exposures_ts_factor_date", table_name="factor_exposures")
    op.drop_table("factor_exposures")
