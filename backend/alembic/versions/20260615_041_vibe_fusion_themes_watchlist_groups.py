"""VIBE-FUSION-001 B5 themes and watchlist groups."""

from __future__ import annotations

from alembic import op


revision = "20260615_041"
down_revision = "20260615_040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS themes_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS themes (
            id BIGINT PRIMARY KEY DEFAULT nextval('themes_id_seq'),
            family_id BIGINT,
            user_id BIGINT,
            slug VARCHAR NOT NULL,
            name VARCHAR NOT NULL,
            name_en VARCHAR,
            category VARCHAR,
            parent_id BIGINT,
            kind VARCHAR NOT NULL DEFAULT 'USER',
            description VARCHAR,
            sort_order INTEGER NOT NULL DEFAULT 100,
            status VARCHAR NOT NULL DEFAULT 'ACTIVE',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(slug)
        )
        """
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS theme_members_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS theme_members (
            id BIGINT PRIMARY KEY DEFAULT nextval('theme_members_id_seq'),
            theme_id BIGINT NOT NULL,
            ts_code VARCHAR NOT NULL,
            stock_name VARCHAR,
            weight DECIMAL(20,8),
            source VARCHAR,
            note VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(theme_id, ts_code)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_theme_members_theme ON theme_members(theme_id)")

    op.execute("CREATE SEQUENCE IF NOT EXISTS watchlist_groups_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS watchlist_groups (
            id BIGINT PRIMARY KEY DEFAULT nextval('watchlist_groups_id_seq'),
            family_id BIGINT,
            user_id BIGINT,
            account_id BIGINT,
            portfolio_id BIGINT,
            name VARCHAR NOT NULL,
            kind VARCHAR NOT NULL DEFAULT 'CUSTOM',
            theme_id BIGINT,
            sort_order INTEGER NOT NULL DEFAULT 100,
            status VARCHAR NOT NULL DEFAULT 'ACTIVE',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    op.execute("ALTER TABLE watchlist ADD COLUMN IF NOT EXISTS group_id BIGINT")


def downgrade() -> None:
    op.execute("ALTER TABLE watchlist DROP COLUMN IF EXISTS group_id")
    op.execute("DROP TABLE IF EXISTS watchlist_groups")
    op.execute("DROP SEQUENCE IF EXISTS watchlist_groups_id_seq")
    op.execute("DROP INDEX IF EXISTS idx_theme_members_theme")
    op.execute("DROP TABLE IF EXISTS theme_members")
    op.execute("DROP SEQUENCE IF EXISTS theme_members_id_seq")
    op.execute("DROP TABLE IF EXISTS themes")
    op.execute("DROP SEQUENCE IF EXISTS themes_id_seq")
