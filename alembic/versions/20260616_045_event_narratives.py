"""Event narrative chain snapshots."""

from __future__ import annotations

from alembic import op


revision = "20260616_045"
down_revision = "20260616_044"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS event_narratives_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS event_narratives (
            id                BIGINT PRIMARY KEY DEFAULT nextval('event_narratives_id_seq'),
            slug              VARCHAR(160) UNIQUE NOT NULL,
            name              VARCHAR(240) NOT NULL,
            summary           TEXT,
            category          VARCHAR(80),
            time_start        TIMESTAMPTZ,
            time_end          TIMESTAMPTZ,
            impact_level      VARCHAR(40),
            confidence        DECIMAL(4,3),
            member_event_ids  JSON NOT NULL DEFAULT '[]'::json,
            tagged_by         VARCHAR(40) NOT NULL DEFAULT 'RULE',
            audit_id          VARCHAR(160),
            status            VARCHAR(40) NOT NULL DEFAULT 'ACTIVE',
            created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_event_narratives_status_time
        ON event_narratives(status, time_end)
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_event_narratives_confidence ON event_narratives(confidence)")


def downgrade() -> None:
    op.drop_index("idx_event_narratives_confidence", table_name="event_narratives")
    op.drop_index("idx_event_narratives_status_time", table_name="event_narratives")
    op.drop_table("event_narratives")
    op.execute("DROP SEQUENCE IF EXISTS event_narratives_id_seq")
