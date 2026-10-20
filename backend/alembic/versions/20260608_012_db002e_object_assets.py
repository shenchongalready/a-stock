"""DB-002E generic object assets."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_012"
down_revision = "20260608_011"
branch_labels = None
depends_on = None

JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "object_assets",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("object_key", sa.String(length=500), nullable=False),
        sa.Column("object_type", sa.String(length=80), nullable=False),
        sa.Column("storage_backend", sa.String(length=40), nullable=False, server_default="local"),
        sa.Column("bucket", sa.String(length=160), nullable=True),
        sa.Column("object_path", sa.Text(), nullable=False),
        sa.Column("original_path", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=96), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("content_type", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="active"),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("object_key", name="uq_object_assets_object_key"),
    )
    op.create_index("idx_object_assets_type_status", "object_assets", ["object_type", "status"])
    op.create_index("idx_object_assets_retention", "object_assets", ["retention_until", "status"])
    op.create_index(
        "idx_object_assets_content_hash",
        "object_assets",
        ["content_hash"],
        postgresql_where=sa.text("content_hash IS NOT NULL"),
    )

    op.add_column("news_object_refs", sa.Column("asset_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_news_object_refs_asset",
        "news_object_refs",
        "object_assets",
        ["asset_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_news_object_refs_asset", "news_object_refs", ["asset_id"])


def downgrade() -> None:
    op.drop_index("idx_news_object_refs_asset", table_name="news_object_refs")
    op.drop_constraint("fk_news_object_refs_asset", "news_object_refs", type_="foreignkey")
    op.drop_column("news_object_refs", "asset_id")
    op.drop_index("idx_object_assets_content_hash", table_name="object_assets")
    op.drop_index("idx_object_assets_retention", table_name="object_assets")
    op.drop_index("idx_object_assets_type_status", table_name="object_assets")
    op.drop_table("object_assets")
