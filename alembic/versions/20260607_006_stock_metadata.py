"""DB-002D stock metadata target table."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260607_006"
down_revision = "20260607_005"
branch_labels = None
depends_on = None

JSONB_EMPTY_ARRAY = sa.text("'[]'::jsonb")
JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "stock_metadata",
        sa.Column("ts_code", sa.String(length=24), primary_key=True),
        sa.Column("symbol", sa.String(length=24), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("area", sa.String(length=80), nullable=True),
        sa.Column("industry", sa.String(length=160), nullable=True),
        sa.Column("market", sa.String(length=80), nullable=True),
        sa.Column("list_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=True),
        sa.Column("sw_industry_l1", sa.String(length=160), nullable=True),
        sa.Column("sw_industry_l2", sa.String(length=160), nullable=True),
        sa.Column("sw_industry_l3", sa.String(length=160), nullable=True),
        sa.Column("aliases", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY),
        sa.Column("concepts", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY),
        sa.Column("concept_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("leadership", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("popularity_tag", sa.String(length=160), nullable=True),
        sa.Column("is_leader", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("leader_concepts", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY),
        sa.Column("source", sa.String(length=240), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_stock_metadata_name", "stock_metadata", ["name"])
    op.create_index("idx_stock_metadata_industry", "stock_metadata", ["industry"])
    op.create_index("idx_stock_metadata_status", "stock_metadata", ["status"])


def downgrade() -> None:
    op.drop_index("idx_stock_metadata_status", table_name="stock_metadata")
    op.drop_index("idx_stock_metadata_industry", table_name="stock_metadata")
    op.drop_index("idx_stock_metadata_name", table_name="stock_metadata")
    op.drop_table("stock_metadata")
