"""NEWS-002 event graph and announcement insights in PostgreSQL."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_013"
down_revision = "20260608_012"
branch_labels = None
depends_on = None

JSONB_EMPTY_ARRAY = sa.text("'[]'::jsonb")
JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.add_column("event_records", sa.Column("event_level", sa.String(length=40), nullable=True))
    op.add_column("event_records", sa.Column("event_region", sa.String(length=80), nullable=True))
    op.add_column("event_records", sa.Column("event_confidence", sa.Numeric(4, 3), nullable=True))
    op.add_column("event_records", sa.Column("affected_industries", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY))
    op.add_column("event_records", sa.Column("affected_topics", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY))
    op.add_column("event_records", sa.Column("confidence_breakdown", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT))
    op.create_index("idx_event_records_confidence", "event_records", ["final_confidence", "event_time"])

    op.create_table(
        "event_source_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_link_id", sa.BigInteger(), nullable=True),
        sa.Column("event_id", sa.String(length=120), sa.ForeignKey("event_records.event_id", ondelete="CASCADE"), nullable=False),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("legacy_news_id", sa.BigInteger(), nullable=True),
        sa.Column("source_role", sa.String(length=40), nullable=True),
        sa.Column("similarity_score", sa.Numeric(6, 4), nullable=True),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("source_type", sa.String(length=80), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_event_source_links_legacy", "event_source_links", ["legacy_link_id"], unique=True, postgresql_where=sa.text("legacy_link_id IS NOT NULL"))
    op.create_index("idx_event_source_links_event", "event_source_links", ["event_id"])
    op.create_index("idx_event_source_links_news", "event_source_links", ["news_id"])

    op.create_table(
        "event_entities",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_entity_link_id", sa.BigInteger(), nullable=True),
        sa.Column("event_id", sa.String(length=120), sa.ForeignKey("event_records.event_id", ondelete="CASCADE"), nullable=False),
        sa.Column("entity_id", sa.String(length=120), nullable=False),
        sa.Column("role", sa.String(length=80), nullable=True),
        sa.Column("confidence", sa.Numeric(6, 4), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_event_entities_legacy", "event_entities", ["legacy_entity_link_id"], unique=True, postgresql_where=sa.text("legacy_entity_link_id IS NOT NULL"))
    op.create_index("idx_event_entities_event", "event_entities", ["event_id"])
    op.create_index("idx_event_entities_entity", "event_entities", ["entity_id"])

    op.create_table(
        "event_stock_impacts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_impact_id", sa.BigInteger(), nullable=True),
        sa.Column("event_id", sa.String(length=120), sa.ForeignKey("event_records.event_id", ondelete="CASCADE"), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("impact_direction", sa.String(length=40), nullable=True),
        sa.Column("impact_level", sa.String(length=40), nullable=True),
        sa.Column("impact_path", sa.Text(), nullable=True),
        sa.Column("mapping_confidence", sa.Numeric(6, 4), nullable=True),
        sa.Column("final_confidence", sa.Numeric(6, 4), nullable=True),
        sa.Column("market_validation", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("reasoning", sa.Text(), nullable=True),
        sa.Column("risks", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_event_stock_impacts_legacy", "event_stock_impacts", ["legacy_impact_id"], unique=True, postgresql_where=sa.text("legacy_impact_id IS NOT NULL"))
    op.create_index("idx_event_stock_impacts_event", "event_stock_impacts", ["event_id"])
    op.create_index("idx_event_stock_impacts_stock", "event_stock_impacts", ["ts_code", "final_confidence"])

    op.create_table(
        "announcement_insights",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_insight_id", sa.BigInteger(), nullable=True),
        sa.Column("legacy_news_id", sa.BigInteger(), nullable=True),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("announcement_id", sa.String(length=160), nullable=True),
        sa.Column("ts_code", sa.String(length=24), nullable=True),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("announcement_type", sa.String(length=80), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("key_points", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY),
        sa.Column("metrics", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("risk_level", sa.String(length=40), nullable=True),
        sa.Column("parsed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_announcement_insights_legacy", "announcement_insights", ["legacy_insight_id"], unique=True, postgresql_where=sa.text("legacy_insight_id IS NOT NULL"))
    op.create_index("uq_announcement_insights_news", "announcement_insights", ["news_id"], unique=True, postgresql_where=sa.text("news_id IS NOT NULL"))
    op.create_index("idx_announcement_insights_stock", "announcement_insights", ["ts_code", "parsed_at"])


def downgrade() -> None:
    op.drop_index("idx_announcement_insights_stock", table_name="announcement_insights")
    op.drop_index("uq_announcement_insights_news", table_name="announcement_insights")
    op.drop_index("uq_announcement_insights_legacy", table_name="announcement_insights")
    op.drop_table("announcement_insights")
    op.drop_index("idx_event_stock_impacts_stock", table_name="event_stock_impacts")
    op.drop_index("idx_event_stock_impacts_event", table_name="event_stock_impacts")
    op.drop_index("uq_event_stock_impacts_legacy", table_name="event_stock_impacts")
    op.drop_table("event_stock_impacts")
    op.drop_index("idx_event_entities_entity", table_name="event_entities")
    op.drop_index("idx_event_entities_event", table_name="event_entities")
    op.drop_index("uq_event_entities_legacy", table_name="event_entities")
    op.drop_table("event_entities")
    op.drop_index("idx_event_source_links_news", table_name="event_source_links")
    op.drop_index("idx_event_source_links_event", table_name="event_source_links")
    op.drop_index("uq_event_source_links_legacy", table_name="event_source_links")
    op.drop_table("event_source_links")
    op.drop_index("idx_event_records_confidence", table_name="event_records")
    for column in (
        "confidence_breakdown",
        "affected_topics",
        "affected_industries",
        "event_confidence",
        "event_region",
        "event_level",
    ):
        op.drop_column("event_records", column)
