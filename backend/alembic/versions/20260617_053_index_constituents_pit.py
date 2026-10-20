"""Add PIT index constituents table.

Revision ID: 20260617_053
Revises: 20260617_052
Create Date: 2026-06-17
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260617_053"
down_revision = "20260617_052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "index_constituents",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("index_code", sa.String(length=24), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("in_date", sa.Date(), nullable=False),
        sa.Column("out_date", sa.Date(), nullable=True),
        sa.Column("weight", sa.Numeric(20, 8), nullable=True),
        sa.Column("source", sa.String(length=40), nullable=False, server_default="tushare:index_weight"),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("index_code", "ts_code", "in_date", "source", name="uq_index_constituents_interval_source"),
    )
    op.create_index("idx_index_constituents_asof", "index_constituents", ["index_code", "in_date", "out_date"])
    op.create_index("idx_index_constituents_stock_asof", "index_constituents", ["ts_code", "in_date", "out_date"])
    op.create_index("idx_index_constituents_snapshot", "index_constituents", ["index_code", "snapshot_date"])


def downgrade() -> None:
    op.drop_index("idx_index_constituents_snapshot", table_name="index_constituents")
    op.drop_index("idx_index_constituents_stock_asof", table_name="index_constituents")
    op.drop_index("idx_index_constituents_asof", table_name="index_constituents")
    op.drop_table("index_constituents")
