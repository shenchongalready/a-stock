"""VIBE-FUSION-001 B3 macro event probabilities."""

from __future__ import annotations

from alembic import op


revision = "20260616_043"
down_revision = "20260616_042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS macro_event_probabilities_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS macro_event_probabilities (
            id BIGINT PRIMARY KEY DEFAULT nextval('macro_event_probabilities_id_seq'),
            source VARCHAR NOT NULL DEFAULT 'polymarket',
            market_slug VARCHAR NOT NULL,
            question VARCHAR NOT NULL,
            category VARCHAR,
            outcome VARCHAR NOT NULL,
            probability DECIMAL(6,5),
            volume DECIMAL(28,4),
            end_date DATE,
            resolved BOOLEAN DEFAULT FALSE,
            raw JSON,
            fetched_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(source, market_slug, outcome)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS macro_event_probabilities")
    op.execute("DROP SEQUENCE IF EXISTS macro_event_probabilities_id_seq")
