"""NEWS-002 normalized news link tables."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_009"
down_revision = "20260608_008"
branch_labels = None
depends_on = None

JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.add_column("news_articles", sa.Column("sentiment", sa.String(length=40), nullable=True))
    op.add_column("news_articles", sa.Column("impact_level", sa.String(length=40), nullable=True))
    op.add_column("news_articles", sa.Column("credibility_score", sa.Numeric(10, 4), nullable=True))
    op.add_column("news_articles", sa.Column("source_type", sa.String(length=40), nullable=True))
    op.add_column("news_articles", sa.Column("source_confidence", sa.Numeric(4, 3), nullable=True))
    op.add_column("news_articles", sa.Column("content_hash", sa.String(length=96), nullable=True))
    op.add_column("news_articles", sa.Column("revision", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("news_articles", sa.Column("source_status", sa.String(length=40), nullable=False, server_default="ACTIVE"))
    op.add_column("news_articles", sa.Column("unavailable_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("news_articles", sa.Column("retracted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("news_articles", sa.Column("last_changed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("idx_news_articles_status_time", "news_articles", ["source_status", "published_at"])
    op.create_index(
        "idx_news_articles_content_hash",
        "news_articles",
        ["content_hash"],
        postgresql_where=sa.text("content_hash IS NOT NULL"),
    )

    op.create_table(
        "news_stock_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("relation_type", sa.String(length=40), nullable=False, server_default="mentioned"),
        sa.Column("match_method", sa.String(length=40), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False, server_default="0.8000"),
        sa.Column("matched_text", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("news_id", "ts_code", "relation_type", name="uq_news_stock_links_news_stock_type"),
    )
    op.create_index("idx_news_stock_links_stock", "news_stock_links", ["ts_code", "confidence"])
    op.create_index("idx_news_stock_links_news", "news_stock_links", ["news_id"])

    op.create_table(
        "news_industry_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("industry_name", sa.String(length=160), nullable=False),
        sa.Column("link_type", sa.String(length=40), nullable=False, server_default="mentioned"),
        sa.Column("match_method", sa.String(length=40), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False, server_default="0.7500"),
        sa.Column("matched_text", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("news_id", "industry_name", "link_type", name="uq_news_industry_links_news_industry_type"),
    )
    op.create_index("idx_news_industry_links_industry", "news_industry_links", ["industry_name", "confidence"])
    op.create_index("idx_news_industry_links_news", "news_industry_links", ["news_id"])

    op.create_table(
        "news_article_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=96), nullable=True),
        sa.Column("source_status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.UniqueConstraint("news_id", "version_no", name="uq_news_article_versions_news_version"),
    )
    op.create_index("idx_news_article_versions_news", "news_article_versions", ["news_id", "version_no"])

    op.create_table(
        "news_source_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("url_hash", sa.String(length=96), nullable=True),
        sa.Column("source_status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unavailable_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retracted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("news_id", "source", "url_hash", name="uq_news_source_links_news_source_url"),
    )
    op.create_index("idx_news_source_links_source_status", "news_source_links", ["source", "source_status"])


def downgrade() -> None:
    op.drop_index("idx_news_source_links_source_status", table_name="news_source_links")
    op.drop_table("news_source_links")
    op.drop_index("idx_news_article_versions_news", table_name="news_article_versions")
    op.drop_table("news_article_versions")
    op.drop_index("idx_news_industry_links_news", table_name="news_industry_links")
    op.drop_index("idx_news_industry_links_industry", table_name="news_industry_links")
    op.drop_table("news_industry_links")
    op.drop_index("idx_news_stock_links_news", table_name="news_stock_links")
    op.drop_index("idx_news_stock_links_stock", table_name="news_stock_links")
    op.drop_table("news_stock_links")
    op.drop_index("idx_news_articles_content_hash", table_name="news_articles")
    op.drop_index("idx_news_articles_status_time", table_name="news_articles")
    for column in (
        "last_changed_at",
        "retracted_at",
        "unavailable_at",
        "source_status",
        "revision",
        "content_hash",
        "source_confidence",
        "source_type",
        "credibility_score",
        "impact_level",
        "sentiment",
    ):
        op.drop_column("news_articles", column)
