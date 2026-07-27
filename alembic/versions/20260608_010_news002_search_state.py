"""NEWS-002 search, user state, and ingest batches."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_010"
down_revision = "20260608_009"
branch_labels = None
depends_on = None

JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.add_column("news_articles", sa.Column("search_vector", postgresql.TSVECTOR(), nullable=True))
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_news_articles_search_vector
        ON news_articles USING GIN (search_vector)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_news_articles_title_trgm
        ON news_articles USING GIN (title gin_trgm_ops)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_news_articles_summary_trgm
        ON news_articles USING GIN (summary gin_trgm_ops)
        """
    )
    op.execute(
        """
        UPDATE news_articles
        SET search_vector =
            setweight(to_tsvector('simple', COALESCE(title, '')), 'A') ||
            setweight(to_tsvector('simple', COALESCE(summary, '')), 'B') ||
            setweight(to_tsvector('simple', COALESCE(content, '')), 'C') ||
            setweight(to_tsvector('simple', COALESCE(source, '')), 'D') ||
            setweight(to_tsvector('simple', COALESCE(news_type, '')), 'D')
        WHERE search_vector IS NULL
        """
    )

    op.create_table(
        "news_ingest_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("batch_key", sa.String(length=160), nullable=False),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("provider", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="running"),
        sa.Column("requested_by_user_id", sa.BigInteger(), sa.ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("account_id", sa.BigInteger(), sa.ForeignKey("investment_accounts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("inserted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("params", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("batch_key", name="uq_news_ingest_batches_batch_key"),
    )
    op.create_index("idx_news_ingest_batches_source_started", "news_ingest_batches", ["source", "started_at"])
    op.create_index("idx_news_ingest_batches_status", "news_ingest_batches", ["status", "started_at"])

    op.create_table(
        "user_news_states",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("news_id", sa.BigInteger(), sa.ForeignKey("news_articles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bookmarked", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", "news_id", name="uq_user_news_states_user_news"),
    )
    op.create_index("idx_user_news_states_user_flags", "user_news_states", ["user_id", "hidden", "bookmarked"])
    op.create_index("idx_user_news_states_news", "user_news_states", ["news_id"])


def downgrade() -> None:
    op.drop_index("idx_user_news_states_news", table_name="user_news_states")
    op.drop_index("idx_user_news_states_user_flags", table_name="user_news_states")
    op.drop_table("user_news_states")
    op.drop_index("idx_news_ingest_batches_status", table_name="news_ingest_batches")
    op.drop_index("idx_news_ingest_batches_source_started", table_name="news_ingest_batches")
    op.drop_table("news_ingest_batches")
    op.execute("DROP INDEX IF EXISTS idx_news_articles_summary_trgm")
    op.execute("DROP INDEX IF EXISTS idx_news_articles_title_trgm")
    op.execute("DROP INDEX IF EXISTS idx_news_articles_search_vector")
    op.drop_column("news_articles", "search_vector")
