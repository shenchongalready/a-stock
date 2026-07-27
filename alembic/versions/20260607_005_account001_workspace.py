"""ACCOUNT-001 account workspace and migration fields."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260607_005"
down_revision = "20260607_004"
branch_labels = None
depends_on = None

JSONB_EMPTY = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.add_column("investment_accounts", sa.Column("legacy_portfolio_id", sa.BigInteger(), nullable=True))
    op.add_column("investment_accounts", sa.Column("account_type", sa.String(length=40), nullable=False, server_default="SECURITIES"))
    op.add_column("investment_accounts", sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY))
    op.create_index(
        "uq_investment_accounts_legacy_portfolio",
        "investment_accounts",
        ["legacy_portfolio_id"],
        unique=True,
        postgresql_where=sa.text("legacy_portfolio_id IS NOT NULL"),
    )

    for name, type_ in (
        ("floating_pnl", sa.Numeric(20, 4)),
        ("floating_pnl_ratio", sa.Numeric(20, 8)),
        ("target_price", sa.Numeric(20, 4)),
        ("stop_loss_price", sa.Numeric(20, 4)),
        ("strategy_tags", sa.Text()),
        ("watch_conditions", sa.Text()),
    ):
        op.add_column("account_positions", sa.Column(name, type_, nullable=True))

    op.add_column("account_trades", sa.Column("reason", sa.Text(), nullable=True))
    op.add_column("account_trades", sa.Column("plan", sa.Text(), nullable=True))
    op.add_column("account_trades", sa.Column("market_context", sa.Text(), nullable=True))
    op.add_column("account_trades", sa.Column("emotion_score", sa.Integer(), nullable=True))
    op.add_column("account_trades", sa.Column("confidence_score", sa.Integer(), nullable=True))
    op.add_column("account_trades", sa.Column("source", sa.String(length=40), nullable=False, server_default="MANUAL"))
    op.add_column("account_trades", sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"))
    op.add_column("account_trades", sa.Column("import_batch_id", sa.BigInteger(), nullable=True))
    op.add_column("account_trades", sa.Column("trade_fingerprint", sa.String(length=128), nullable=True))
    op.create_index(
        "uq_account_trades_fingerprint",
        "account_trades",
        ["account_id", "trade_fingerprint"],
        unique=True,
        postgresql_where=sa.text("trade_fingerprint IS NOT NULL AND status = 'ACTIVE'"),
    )

    op.add_column("account_cash_flows", sa.Column("source", sa.String(length=40), nullable=False, server_default="MANUAL"))
    op.add_column("account_cash_flows", sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"))
    op.add_column("account_cash_flows", sa.Column("import_batch_id", sa.BigInteger(), nullable=True))

    op.create_table(
        "account_trade_reviews",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_review_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("trade_id", sa.BigInteger(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("review_date", sa.Date(), nullable=False),
        sa.Column("mistake_tags", sa.Text(), nullable=True),
        sa.Column("lesson", sa.Text(), nullable=True),
        sa.Column("next_action", sa.Text(), nullable=True),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("llm_summary", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index(
        "uq_account_trade_reviews_legacy",
        "account_trade_reviews",
        ["legacy_review_id"],
        unique=True,
        postgresql_where=sa.text("legacy_review_id IS NOT NULL"),
    )
    op.create_index("idx_account_trade_reviews_account", "account_trade_reviews", ["account_id", "review_date"])

    op.create_table(
        "account_import_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("broker_template", sa.String(length=80), nullable=False),
        sa.Column("file_name", sa.String(length=240), nullable=False),
        sa.Column("file_hash", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="PREVIEW"),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("new_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicate_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("conflict_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("invalid_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reverted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_account_import_batches_file", "account_import_batches", ["account_id", "file_hash"], unique=True)

    op.create_table(
        "account_import_rows",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("fingerprint", sa.String(length=128), nullable=True),
        sa.Column("raw_data", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("normalized_data", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("trade_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_account_import_rows_batch", "account_import_rows", ["batch_id", "row_number"])


def downgrade() -> None:
    op.drop_table("account_import_rows")
    op.drop_table("account_import_batches")
    op.drop_table("account_trade_reviews")
    op.drop_index("uq_account_trades_fingerprint", table_name="account_trades")
    for column in ("trade_fingerprint", "import_batch_id", "status", "source", "confidence_score", "emotion_score", "market_context", "plan", "reason"):
        op.drop_column("account_trades", column)
    for column in ("import_batch_id", "status", "source"):
        op.drop_column("account_cash_flows", column)
    for column in ("watch_conditions", "strategy_tags", "stop_loss_price", "target_price", "floating_pnl_ratio", "floating_pnl"):
        op.drop_column("account_positions", column)
    op.drop_index("uq_investment_accounts_legacy_portfolio", table_name="investment_accounts")
    op.drop_column("investment_accounts", "metadata")
    op.drop_column("investment_accounts", "account_type")
    op.drop_column("investment_accounts", "legacy_portfolio_id")
