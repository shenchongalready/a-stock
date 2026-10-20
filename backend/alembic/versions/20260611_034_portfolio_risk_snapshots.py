"""PERF portfolio risk snapshots."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260611_034"
down_revision = "20260611_033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "portfolio_risk_snapshots",
        sa.Column("snapshot_scope", sa.String(length=64), nullable=False),
        sa.Column("query_version", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("account_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("latest_trade_date", sa.Date(), nullable=False),
        sa.Column("realtime", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("policy_key", sa.String(length=120), nullable=False, server_default="default"),
        sa.Column("position_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("risk_level", sa.String(length=32), nullable=True),
        sa.Column("risk_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("risk_exposure", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("position_suggestions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint(
            "snapshot_scope",
            "query_version",
            "user_id",
            "account_id",
            "portfolio_id",
            "latest_trade_date",
            "realtime",
            "policy_key",
            name="pk_portfolio_risk_snapshots",
        ),
    )
    op.create_index("idx_portfolio_risk_snapshots_account_generated", "portfolio_risk_snapshots", ["user_id", "account_id", "generated_at"])
    op.create_index("idx_portfolio_risk_snapshots_trade_date", "portfolio_risk_snapshots", ["latest_trade_date"])
    op.create_index("idx_portfolio_risk_snapshots_risk_level", "portfolio_risk_snapshots", ["risk_level"])


def downgrade() -> None:
    op.drop_index("idx_portfolio_risk_snapshots_risk_level", table_name="portfolio_risk_snapshots")
    op.drop_index("idx_portfolio_risk_snapshots_trade_date", table_name="portfolio_risk_snapshots")
    op.drop_index("idx_portfolio_risk_snapshots_account_generated", table_name="portfolio_risk_snapshots")
    op.drop_table("portfolio_risk_snapshots")
