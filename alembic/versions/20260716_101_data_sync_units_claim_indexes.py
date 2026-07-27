"""Add online indexes for data_sync_units claim and recency paths.

Codex-DB isolated validation (2026-07-16) established the final index shapes:

- ``idx_data_sync_units_claimable_group_id`` made the claim path 19x faster;
  concurrent build time was 2.2s.  The partial predicate exactly matches the
  existing claim eligibility rule, while the query's ``FOR UPDATE SKIP LOCKED``
  semantics remain unchanged.
- ``idx_data_sync_units_updated_at_id`` made the 24-hour aggregate path 72x
  faster and the latest-row path 8600x faster; concurrent build time was 1.8s.

Both indexes are purely additive and are built/dropped outside Alembic's
transaction via ``autocommit_block`` so PostgreSQL can execute
``CREATE/DROP INDEX CONCURRENTLY`` without blocking normal writes.

Revision ID: 20260716_101
Revises: 20260715_100
Create Date: 2026-07-16
"""

from __future__ import annotations

from alembic import op


revision = "20260716_101"
down_revision = "20260715_100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_data_sync_units_claimable_group_id
            ON data_sync_units (group_key, id)
            WHERE status IN ('PENDING', 'FAILED')
              AND attempt_count < max_attempts
            """
        )
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_data_sync_units_updated_at_id
            ON data_sync_units (updated_at DESC, id DESC)
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_data_sync_units_updated_at_id")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_data_sync_units_claimable_group_id")
