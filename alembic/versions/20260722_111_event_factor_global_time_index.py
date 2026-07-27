"""Add the global event-factor recency index.

Revision ID: 20260722_111
Revises: 20260721_110
Create Date: 2026-07-22

The index is an online, rebuildable access path.  No business data or schema
columns are added, and downgrade removes only this index.
"""

from __future__ import annotations

from alembic import op


revision: str = "20260722_111"
down_revision: str | None = "20260721_110"
branch_labels: str | None = None
depends_on: str | None = None


_INDEX_NAME = "idx_event_impacts_factor_global_time"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX_NAME}
            ON event_stock_impacts (effective_time DESC, id DESC)
            WHERE market_validation IS NOT NULL
              AND market_validation <> '{{}}'::jsonb
            """
        )
    op.execute("ANALYZE event_stock_impacts")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX_NAME}")
