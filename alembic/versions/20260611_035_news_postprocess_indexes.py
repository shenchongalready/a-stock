"""PERF news postprocess backlog indexes."""

from __future__ import annotations

from alembic import op


revision = "20260611_035"
down_revision = "20260611_034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_news_articles_missing_search_vector
            ON news_articles (id)
            WHERE search_vector IS NULL
              AND COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
            """
        )
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_news_object_refs_news_type_active
            ON news_object_refs (news_id, object_type)
            WHERE COALESCE(status, 'active') = 'active'
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_news_object_refs_news_type_active")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_news_articles_missing_search_vector")
