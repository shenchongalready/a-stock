"""PERF announcement insight unit resume index."""

from __future__ import annotations

from alembic import op


revision = "20260611_036"
down_revision = "20260611_035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_data_sync_units_announcement_entity_done
            ON data_sync_units (group_key, dataset, entity_id, status)
            WHERE dataset = 'announcement_insights'
              AND status IN ('OK', 'FAILED', 'SKIPPED')
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_data_sync_units_announcement_entity_done")
