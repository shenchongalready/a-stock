"""Add keyset indexes for bounded account-review pagination.

Revision ID: 20260721_109
Revises: 20260719_108
Create Date: 2026-07-21

The revision adds indexes only.  It performs no data backfill or rewrite.
"""

from __future__ import annotations

from alembic import op


revision: str = "20260721_109"
down_revision: str | None = "20260719_108"
branch_labels: str | None = None
depends_on: str | None = None


_USER_INDEX = "idx_account_trade_reviews_user_date_id"
_USER_ACCOUNT_INDEX = "idx_account_trade_reviews_user_account_date_id"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE INDEX {_USER_INDEX}
        ON account_trade_reviews (user_id, review_date DESC, id DESC)
        """
    )
    op.execute(
        f"""
        CREATE INDEX {_USER_ACCOUNT_INDEX}
        ON account_trade_reviews (user_id, account_id, review_date DESC, id DESC)
        """
    )
    op.execute("ANALYZE account_trade_reviews")


def downgrade() -> None:
    op.drop_index(_USER_ACCOUNT_INDEX, table_name="account_trade_reviews")
    op.drop_index(_USER_INDEX, table_name="account_trade_reviews")
