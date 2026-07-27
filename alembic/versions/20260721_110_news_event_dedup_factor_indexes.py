"""Add bounded news dedup and event-factor access paths.

Revision ID: 20260721_110
Revises: 20260721_109
Create Date: 2026-07-21

``effective_time`` is a rebuildable projection of the event time (falling back
to the impact creation time), not an independent business fact.  Downgrade
therefore removes only derived data and the two access-path indexes.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision: str = "20260721_110"
down_revision: str | None = "20260721_109"
branch_labels: str | None = None
depends_on: str | None = None


_NEWS_INDEX = "idx_news_active_norm_title_time"
_IMPACT_INDEX = "idx_event_impacts_factor_code_time"


def upgrade() -> None:
    op.add_column(
        "event_stock_impacts",
        sa.Column("effective_time", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        """
        UPDATE event_stock_impacts impacts
        SET effective_time = COALESCE(events.event_time, impacts.created_at)
        FROM event_records events
        WHERE events.event_id = impacts.event_id
          AND impacts.effective_time IS NULL
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM event_stock_impacts
                WHERE effective_time IS NULL
            ) THEN
                RAISE EXCEPTION 'event_stock_impacts.effective_time backfill left NULL rows';
            END IF;
        END
        $$
        """
    )
    op.alter_column("event_stock_impacts", "effective_time", nullable=False)

    with op.get_context().autocommit_block():
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {_NEWS_INDEX}
            ON news_articles (
                regexp_replace(
                    normalize(COALESCE(title, ''), NFKC),
                    '[[:space:]]+',
                    '',
                    'g'
                ),
                COALESCE(published_at, created_at) DESC
            )
            WHERE COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
            """
        )
        op.execute(
            f"""
            CREATE INDEX CONCURRENTLY IF NOT EXISTS {_IMPACT_INDEX}
            ON event_stock_impacts (ts_code, effective_time DESC, id DESC)
            INCLUDE (event_id)
            WHERE market_validation IS NOT NULL
              AND market_validation <> '{{}}'::jsonb
            """
        )

    op.execute("ANALYZE news_articles")
    op.execute("ANALYZE event_stock_impacts")


def downgrade() -> None:
    """Drop rebuildable projections only; no business facts are lost."""
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_IMPACT_INDEX}")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_NEWS_INDEX}")
    op.drop_column("event_stock_impacts", "effective_time")
