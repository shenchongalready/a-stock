"""Add action_queue source idempotency index.

Revision ID: 20260617_047
Revises: 20260616_046
Create Date: 2026-06-17
"""

from alembic import op


revision = "20260617_047"
down_revision = "20260616_046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY source_type, source_id
                       ORDER BY id ASC
                   ) AS rn
            FROM action_queue
        )
        DELETE FROM action_queue q
        USING ranked r
        WHERE q.id = r.id
          AND r.rn > 1
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_action_queue_source
        ON action_queue(source_type, source_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_action_queue_source")
