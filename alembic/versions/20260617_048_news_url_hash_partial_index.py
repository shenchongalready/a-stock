"""Align news url_hash uniqueness with partial upsert predicate.

Revision ID: 20260617_048
Revises: 20260617_047
Create Date: 2026-06-17
"""

from alembic import op


revision = "20260617_048"
down_revision = "20260617_047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE IF EXISTS news_articles DROP CONSTRAINT IF EXISTS news_articles_url_hash_key")
    op.execute("DROP INDEX IF EXISTS uq_news_articles_url_hash")
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_news_articles_url_hash
        ON news_articles(url_hash)
        WHERE url_hash IS NOT NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_news_articles_url_hash")
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_news_articles_url_hash
        ON news_articles(url_hash)
        """
    )
