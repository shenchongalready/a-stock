"""PERF event extraction backfill indexes."""

from __future__ import annotations

from alembic import op


revision = "20260611_037"
down_revision = "20260611_036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_event_source_links_legacy_news
            ON event_source_links (legacy_news_id)
            WHERE legacy_news_id IS NOT NULL
            """
        )
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_data_sync_units_event_extraction_entity_done
            ON data_sync_units (group_key, dataset, entity_id, status)
            WHERE dataset = 'event_extraction'
              AND status IN ('OK', 'SKIPPED')
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_data_sync_units_event_extraction_entity_done")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_event_source_links_legacy_news")
