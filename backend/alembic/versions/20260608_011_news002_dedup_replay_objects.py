"""NEWS-002 dedup clusters, batch links, and object refs."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_011"
down_revision = "20260608_010"
branch_labels = None
depends_on = None

JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "news_dedup_clusters",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("cluster_key", sa.String(length=160), nullable=False),
        sa.Column("canonical_news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title_fingerprint", sa.String(length=160), nullable=True),
        sa.Column("content_hash", sa.String(length=96), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="active"),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("cluster_key", name="uq_news_dedup_clusters_cluster_key"),
    )
    op.create_index("idx_news_dedup_clusters_canonical", "news_dedup_clusters", ["canonical_news_id"])
    op.create_index("idx_news_dedup_clusters_status", "news_dedup_clusters", ["status", "updated_at"])

    op.create_table(
        "news_dedup_cluster_members",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("cluster_id", sa.BigInteger(), sa.ForeignKey("news_dedup_clusters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("member_role", sa.String(length=40), nullable=False, server_default="duplicate"),
        sa.Column("similarity", sa.Numeric(5, 4), nullable=False, server_default="1.0000"),
        sa.Column("dedup_rule", sa.String(length=80), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("cluster_id", "news_id", name="uq_news_dedup_cluster_members_cluster_news"),
    )
    op.create_index("idx_news_dedup_cluster_members_news", "news_dedup_cluster_members", ["news_id"])

    op.create_table(
        "news_ingest_batch_articles",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("batch_id", sa.BigInteger(), sa.ForeignKey("news_ingest_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=True),
        sa.Column("legacy_news_id", sa.BigInteger(), nullable=True),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("url_hash", sa.String(length=96), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_news_ingest_batch_articles_batch", "news_ingest_batch_articles", ["batch_id", "action"])
    op.create_index("idx_news_ingest_batch_articles_news", "news_ingest_batch_articles", ["news_id"])

    op.create_table(
        "news_object_refs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("object_type", sa.String(length=40), nullable=False),
        sa.Column("storage_backend", sa.String(length=40), nullable=False, server_default="local"),
        sa.Column("object_path", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=96), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="active"),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("news_id", "object_type", "object_path", name="uq_news_object_refs_news_type_path"),
    )
    op.create_index("idx_news_object_refs_type_status", "news_object_refs", ["object_type", "status"])


def downgrade() -> None:
    op.drop_index("idx_news_object_refs_type_status", table_name="news_object_refs")
    op.drop_table("news_object_refs")
    op.drop_index("idx_news_ingest_batch_articles_news", table_name="news_ingest_batch_articles")
    op.drop_index("idx_news_ingest_batch_articles_batch", table_name="news_ingest_batch_articles")
    op.drop_table("news_ingest_batch_articles")
    op.drop_index("idx_news_dedup_cluster_members_news", table_name="news_dedup_cluster_members")
    op.drop_table("news_dedup_cluster_members")
    op.drop_index("idx_news_dedup_clusters_status", table_name="news_dedup_clusters")
    op.drop_index("idx_news_dedup_clusters_canonical", table_name="news_dedup_clusters")
    op.drop_table("news_dedup_clusters")
