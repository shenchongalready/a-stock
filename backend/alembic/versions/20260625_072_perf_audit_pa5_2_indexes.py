"""PERF-AUDIT PA-5-2: missing-index batch (P0 #3 news recency sort, #5 account user_id).

Pure additive DDL — indexes never change query results (zero equivalence risk).
  * #3  news_articles recency sort: expression btree on ``COALESCE(published_at, created_at) DESC``
        serves the ``/news`` list ``ORDER BY COALESCE(published_at, created_at) DESC LIMIT N``
        (``services/news/query.py:167`` et al.), which otherwise sorts the full filtered set.
  * #5  account hot-path user scoping: ``account_workspace_service`` positions/trades/cash_flows
        reads (``:294/:512/:601``) filter ``user_id = ? AND status = 'ACTIVE'`` (also enforced by
        RLS) but only ``account_id``-leading indexes existed; trades/cash_flows also order by
        ``trade_date``/``flow_date`` DESC.

Built CONCURRENTLY on populated tables (post-hoc-index idiom, cf. 035/036/037).
EXPLAIN (ANALYZE, BUFFERS) before/after owed to staging — no live DB in the sandbox.

Revision ID: 20260625_072
Revises: 20260624_071
Create Date: 2026-06-25
"""

from __future__ import annotations

from alembic import op

revision = "20260625_072"
down_revision = "20260624_071"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        # #3 — news list recency sort (expression index matches ORDER BY COALESCE(...) DESC)
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_news_articles_recency
            ON news_articles ((COALESCE(published_at, created_at)) DESC)
            """
        )
        # #5 — account hot-path user_id scoping (filter user_id + status, sort by date)
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_account_positions_user_status
            ON account_positions (user_id, status)
            """
        )
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_account_trades_user_status_date
            ON account_trades (user_id, status, trade_date DESC)
            """
        )
        op.execute(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_account_cash_flows_user_status_date
            ON account_cash_flows (user_id, status, flow_date DESC)
            """
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_account_cash_flows_user_status_date")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_account_trades_user_status_date")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_account_positions_user_status")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_news_articles_recency")
