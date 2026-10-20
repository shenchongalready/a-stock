"""VIBE-FUSION-001 B4 news theme tags."""

from __future__ import annotations

from alembic import op


revision = "20260616_042"
down_revision = "20260615_041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE IF EXISTS news_events ADD COLUMN IF NOT EXISTS title_cn VARCHAR")
    op.execute("ALTER TABLE IF EXISTS news_events ADD COLUMN IF NOT EXISTS title_translated_by VARCHAR")
    op.execute("ALTER TABLE IF EXISTS news_articles ADD COLUMN IF NOT EXISTS title_cn VARCHAR")
    op.execute("ALTER TABLE IF EXISTS news_articles ADD COLUMN IF NOT EXISTS title_translated_by VARCHAR")
    op.execute("CREATE SEQUENCE IF NOT EXISTS news_theme_tags_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS news_theme_tags (
            id BIGINT PRIMARY KEY DEFAULT nextval('news_theme_tags_id_seq'),
            news_id BIGINT,
            event_id VARCHAR,
            theme_id BIGINT NOT NULL,
            confidence DECIMAL(4,3),
            tagged_by VARCHAR NOT NULL,
            evidence VARCHAR,
            audit_id VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(news_id, theme_id)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_news_theme_tags_theme ON news_theme_tags(theme_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_news_theme_tags_theme")
    op.execute("DROP TABLE IF EXISTS news_theme_tags")
    op.execute("DROP SEQUENCE IF EXISTS news_theme_tags_id_seq")
    op.execute("ALTER TABLE IF EXISTS news_articles DROP COLUMN IF EXISTS title_translated_by")
    op.execute("ALTER TABLE IF EXISTS news_articles DROP COLUMN IF EXISTS title_cn")
    op.execute("ALTER TABLE IF EXISTS news_events DROP COLUMN IF EXISTS title_translated_by")
    op.execute("ALTER TABLE IF EXISTS news_events DROP COLUMN IF EXISTS title_cn")
