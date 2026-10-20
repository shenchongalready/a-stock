"""ACCOUNT-002 research portfolios."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260610_025"
down_revision = "20260609_024"
branch_labels = None
depends_on = None

JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "research_portfolios",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("portfolio_type", sa.String(length=40), nullable=False, server_default="TARGET"),
        sa.Column("source_account_id", sa.BigInteger(), nullable=True),
        sa.Column("benchmark", sa.String(length=80), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=False, server_default="CNY"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("constraints", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["user_id"], ["app_users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_account_id"], ["investment_accounts.id"], ondelete="SET NULL"),
        sa.CheckConstraint("portfolio_type IN ('TARGET', 'SIMULATION', 'SNAPSHOT')", name="ck_research_portfolios_type"),
        sa.CheckConstraint("status IN ('ACTIVE', 'ARCHIVED')", name="ck_research_portfolios_status"),
    )
    op.create_index("idx_research_portfolios_user", "research_portfolios", ["user_id", "status"])
    op.create_index("idx_research_portfolios_source_account", "research_portfolios", ["source_account_id"])

    op.create_table(
        "research_portfolio_positions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("target_weight", sa.Numeric(18, 8), nullable=False, server_default="0"),
        sa.Column("quantity", sa.Numeric(24, 6), nullable=True),
        sa.Column("avg_cost", sa.Numeric(18, 6), nullable=True),
        sa.Column("snapshot_price", sa.Numeric(18, 6), nullable=True),
        sa.Column("market_value", sa.Numeric(24, 6), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=40), nullable=False, server_default="MANUAL"),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["portfolio_id"], ["research_portfolios.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["app_users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("portfolio_id", "ts_code", name="uq_research_portfolio_positions_code"),
        sa.CheckConstraint("target_weight >= 0", name="ck_research_positions_weight_nonnegative"),
    )
    op.create_index("idx_research_positions_user", "research_portfolio_positions", ["user_id"])
    op.create_index("idx_research_positions_portfolio", "research_portfolio_positions", ["portfolio_id"])


def downgrade() -> None:
    op.drop_index("idx_research_positions_portfolio", table_name="research_portfolio_positions")
    op.drop_index("idx_research_positions_user", table_name="research_portfolio_positions")
    op.drop_table("research_portfolio_positions")
    op.drop_index("idx_research_portfolios_source_account", table_name="research_portfolios")
    op.drop_index("idx_research_portfolios_user", table_name="research_portfolios")
    op.drop_table("research_portfolios")
