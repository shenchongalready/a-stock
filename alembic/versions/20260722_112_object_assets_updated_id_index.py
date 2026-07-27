"""Add the bounded object-assets listing index.

Revision ID: 20260722_112
Revises: 20260722_111
Create Date: 2026-07-22

The index is an online, rebuildable access path.  No business data is changed.
"""

from __future__ import annotations

from alembic import op


revision: str = "20260722_112"
down_revision: str | None = "20260722_111"
branch_labels: str | None = None
depends_on: str | None = None


_INDEX_NAME = "idx_object_assets_updated_id"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX_NAME}
            ON object_assets (updated_at DESC, id DESC)
            """
        )
    op.execute("ANALYZE object_assets")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX_NAME}")
