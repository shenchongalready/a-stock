"""Add PIT industry classification and membership tables.

Revision ID: 20260617_054
Revises: 20260617_053
Create Date: 2026-06-17
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260617_054"
down_revision = "20260617_053"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "industry_classification",
        sa.Column("industry_code", sa.String(length=40), primary_key=True),
        sa.Column("industry_name", sa.String(length=160), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("parent_code", sa.String(length=40), nullable=True),
        sa.Column("source", sa.String(length=40), nullable=False, server_default="tushare:index_classify"),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_industry_classification_parent", "industry_classification", ["parent_code", "level"])

    op.create_table(
        "industry_membership",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("industry_code", sa.String(length=40), nullable=False),
        sa.Column("industry_name", sa.String(length=160), nullable=True),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("in_date", sa.Date(), nullable=False),
        sa.Column("out_date", sa.Date(), nullable=True),
        sa.Column("source", sa.String(length=40), nullable=False, server_default="tushare:index_member_all"),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("ts_code", "industry_code", "level", "in_date", "source", name="uq_industry_membership_interval_source"),
    )
    op.create_index("idx_industry_membership_stock_asof", "industry_membership", ["ts_code", "level", "in_date", "out_date"])
    op.create_index("idx_industry_membership_industry_asof", "industry_membership", ["industry_code", "in_date", "out_date"])


def downgrade() -> None:
    op.drop_index("idx_industry_membership_industry_asof", table_name="industry_membership")
    op.drop_index("idx_industry_membership_stock_asof", table_name="industry_membership")
    op.drop_table("industry_membership")
    op.drop_index("idx_industry_classification_parent", table_name="industry_classification")
    op.drop_table("industry_classification")
