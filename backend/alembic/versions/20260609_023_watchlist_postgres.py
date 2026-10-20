"""DB-002H watchlist PostgreSQL authority."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260609_023"
down_revision = "20260609_022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "watchlist",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("family_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=True),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("source", sa.String(length=80), nullable=False, server_default="MANUAL"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_watchlist_owner", "watchlist", ["user_id", "account_id", "status"])
    op.create_index("idx_watchlist_ts_code", "watchlist", ["ts_code"])
    op.create_index(
        "uq_watchlist_owner_code",
        "watchlist",
        ["user_id", "account_id", "ts_code"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )


def downgrade() -> None:
    op.drop_index("uq_watchlist_owner_code", table_name="watchlist")
    op.drop_index("idx_watchlist_ts_code", table_name="watchlist")
    op.drop_index("idx_watchlist_owner", table_name="watchlist")
    op.drop_table("watchlist")
