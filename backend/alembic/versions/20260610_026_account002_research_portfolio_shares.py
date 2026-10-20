"""ACCOUNT-002 research portfolio sharing."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260610_026"
down_revision = "20260610_025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "research_portfolio_shares",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=False),
        sa.Column("owner_user_id", sa.BigInteger(), nullable=False),
        sa.Column("shared_with_user_id", sa.BigInteger(), nullable=False),
        sa.Column("permission", sa.String(length=40), nullable=False, server_default="VIEW"),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["portfolio_id"], ["research_portfolios.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["app_users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["shared_with_user_id"], ["app_users.id"], ondelete="CASCADE"),
        sa.CheckConstraint("permission IN ('VIEW')", name="ck_research_portfolio_shares_permission"),
        sa.CheckConstraint("status IN ('ACTIVE', 'REVOKED')", name="ck_research_portfolio_shares_status"),
        sa.CheckConstraint("owner_user_id <> shared_with_user_id", name="ck_research_portfolio_shares_not_self"),
    )
    op.create_index(
        "uq_research_portfolio_active_share",
        "research_portfolio_shares",
        ["portfolio_id", "shared_with_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index("idx_research_portfolio_shares_owner", "research_portfolio_shares", ["owner_user_id", "status"])
    op.create_index("idx_research_portfolio_shares_recipient", "research_portfolio_shares", ["shared_with_user_id", "status"])


def downgrade() -> None:
    op.drop_index("idx_research_portfolio_shares_recipient", table_name="research_portfolio_shares")
    op.drop_index("idx_research_portfolio_shares_owner", table_name="research_portfolio_shares")
    op.drop_index("uq_research_portfolio_active_share", table_name="research_portfolio_shares")
    op.drop_table("research_portfolio_shares")
