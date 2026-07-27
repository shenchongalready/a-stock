"""ACCOUNT-001 drop runtime legacy portfolio mapping."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260608_007"
down_revision = "20260607_006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("uq_investment_accounts_legacy_portfolio", table_name="investment_accounts")
    op.drop_column("investment_accounts", "legacy_portfolio_id")


def downgrade() -> None:
    op.add_column("investment_accounts", sa.Column("legacy_portfolio_id", sa.BigInteger(), nullable=True))
    op.create_index(
        "uq_investment_accounts_legacy_portfolio",
        "investment_accounts",
        ["legacy_portfolio_id"],
        unique=True,
        postgresql_where=sa.text("legacy_portfolio_id IS NOT NULL"),
    )
