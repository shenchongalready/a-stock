"""migration contracts and store templates

Revision ID: 20260607_003
Revises: 20260607_002
Create Date: 2026-06-07
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260607_003"
down_revision = "20260607_002"
branch_labels = None
depends_on = None


JSONB_EMPTY = sa.text("'{}'::jsonb")


def _create_hypertable(table_name: str, time_column: str) -> None:
    op.execute(
        f"""
        SELECT create_hypertable(
            '{table_name}',
            '{time_column}',
            if_not_exists => TRUE,
            migrate_data => TRUE
        )
        """
    )


def upgrade() -> None:
    op.create_table(
        "migration_table_contracts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("target_table", sa.String(length=128), nullable=True),
        sa.Column("target_store", sa.String(length=40), nullable=False),
        sa.Column("migration_phase", sa.String(length=40), nullable=False, server_default="DB-002C"),
        sa.Column("category", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("authority", sa.String(length=40), nullable=False, server_default="duckdb"),
        sa.Column("write_mode", sa.String(length=40), nullable=False, server_default="shadow_readonly"),
        sa.Column("schema_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("notes", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("schema_version > 0", name="ck_migration_table_contracts_schema_version"),
        sa.UniqueConstraint("source_table", name="uq_migration_table_contracts_source_table"),
    )
    op.create_index(
        "idx_migration_table_contracts_target_store",
        "migration_table_contracts",
        ["target_store", "migration_phase"],
    )

    op.create_table(
        "migration_reconciliation_checks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("batch_key", sa.String(length=160), nullable=False),
        sa.Column("source_table", sa.String(length=128), nullable=False),
        sa.Column("target_table", sa.String(length=128), nullable=True),
        sa.Column("source_count", sa.BigInteger(), nullable=True),
        sa.Column("target_count", sa.BigInteger(), nullable=True),
        sa.Column("source_checksum", sa.String(length=96), nullable=True),
        sa.Column("target_checksum", sa.String(length=96), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index(
        "idx_migration_reconciliation_batch",
        "migration_reconciliation_checks",
        ["batch_key", "status"],
    )
    op.create_index(
        "idx_migration_reconciliation_source",
        "migration_reconciliation_checks",
        ["source_table", "checked_at"],
    )

    op.create_table(
        "migration_store_adapters",
        sa.Column("adapter_key", sa.String(length=80), primary_key=True),
        sa.Column("adapter_type", sa.String(length=40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("config", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.execute(
        """
        INSERT INTO migration_store_adapters (adapter_key, adapter_type, enabled, config)
        VALUES
            ('postgresql.primary', 'postgresql', true, '{}'::jsonb),
            ('timescaledb.primary', 'timescaledb', true, '{}'::jsonb),
            ('clickhouse.future', 'clickhouse', false, '{}'::jsonb)
        """
    )

    op.create_table(
        "app_users",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_user_id", sa.BigInteger(), nullable=True),
        sa.Column("username", sa.String(length=120), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("email", sa.String(length=240), nullable=True),
        sa.Column("role", sa.String(length=40), nullable=False, server_default="USER"),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_app_users_legacy_user_id", "app_users", ["legacy_user_id"], unique=True, postgresql_where=sa.text("legacy_user_id IS NOT NULL"))
    op.create_index("uq_app_users_username", "app_users", ["username"], unique=True)
    op.create_index("uq_app_users_email", "app_users", ["email"], unique=True, postgresql_where=sa.text("email IS NOT NULL"))

    op.create_table(
        "investment_accounts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_account_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("broker_name", sa.String(length=160), nullable=False),
        sa.Column("account_name", sa.String(length=160), nullable=False),
        sa.Column("account_no_masked", sa.String(length=120), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=False, server_default="CNY"),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_investment_accounts_legacy", "investment_accounts", ["legacy_account_id"], unique=True, postgresql_where=sa.text("legacy_account_id IS NOT NULL"))
    op.create_index("idx_investment_accounts_user", "investment_accounts", ["user_id", "status"])

    op.create_table(
        "account_positions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_position_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("quantity", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("available_quantity", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("avg_cost", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("latest_price", sa.Numeric(20, 4), nullable=True),
        sa.Column("market_value", sa.Numeric(20, 4), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_account_positions_legacy", "account_positions", ["legacy_position_id"], unique=True, postgresql_where=sa.text("legacy_position_id IS NOT NULL"))
    op.create_index("uq_account_positions_account_stock", "account_positions", ["account_id", "ts_code"], unique=True)

    op.create_table(
        "account_trades",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_trade_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("trade_time", sa.Time(), nullable=True),
        sa.Column("side", sa.String(length=24), nullable=False),
        sa.Column("price", sa.Numeric(20, 4), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 4), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("fee", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("tax", sa.Numeric(20, 4), nullable=False, server_default="0"),
        sa.Column("external_id", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_account_trades_legacy", "account_trades", ["legacy_trade_id"], unique=True, postgresql_where=sa.text("legacy_trade_id IS NOT NULL"))
    op.create_index("idx_account_trades_account_date", "account_trades", ["account_id", "trade_date"])

    op.create_table(
        "account_cash_flows",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_cash_flow_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("flow_type", sa.String(length=40), nullable=False),
        sa.Column("flow_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(20, 4), nullable=False),
        sa.Column("currency", sa.String(length=16), nullable=False, server_default="CNY"),
        sa.Column("ts_code", sa.String(length=24), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_account_cash_flows_legacy", "account_cash_flows", ["legacy_cash_flow_id"], unique=True, postgresql_where=sa.text("legacy_cash_flow_id IS NOT NULL"))
    op.create_index("idx_account_cash_flows_account_date", "account_cash_flows", ["account_id", "flow_date"])

    op.create_table(
        "report_documents",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_report_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("report_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("content_markdown", sa.Text(), nullable=True),
        sa.Column("object_path", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="DRAFT"),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_report_documents_legacy", "report_documents", ["legacy_report_id"], unique=True, postgresql_where=sa.text("legacy_report_id IS NOT NULL"))
    op.create_index("idx_report_documents_user_type", "report_documents", ["user_id", "report_type", "generated_at"])

    op.create_table(
        "news_articles",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("legacy_news_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=80), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("url_hash", sa.String(length=96), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("news_type", sa.String(length=40), nullable=False, server_default="other"),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("country", sa.String(length=40), nullable=True),
        sa.Column("raw_object_path", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_news_articles_legacy", "news_articles", ["legacy_news_id"], unique=True, postgresql_where=sa.text("legacy_news_id IS NOT NULL"))
    op.create_index("uq_news_articles_url_hash", "news_articles", ["url_hash"], unique=True, postgresql_where=sa.text("url_hash IS NOT NULL"))
    op.create_index("idx_news_articles_source_time", "news_articles", ["source", "published_at"])

    op.create_table(
        "event_records",
        sa.Column("event_id", sa.String(length=120), primary_key=True),
        sa.Column("legacy_event_id", sa.String(length=120), nullable=True),
        sa.Column("event_title", sa.Text(), nullable=False),
        sa.Column("event_summary", sa.Text(), nullable=True),
        sa.Column("event_type", sa.String(length=80), nullable=True),
        sa.Column("polarity", sa.String(length=40), nullable=True),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=True),
        sa.Column("final_confidence", sa.Numeric(4, 3), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_event_records_time", "event_records", ["event_time"])

    op.create_table(
        "ts_daily_quotes",
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(20, 4), nullable=True),
        sa.Column("high", sa.Numeric(20, 4), nullable=True),
        sa.Column("low", sa.Numeric(20, 4), nullable=True),
        sa.Column("close", sa.Numeric(20, 4), nullable=True),
        sa.Column("pre_close", sa.Numeric(20, 4), nullable=True),
        sa.Column("pct_chg", sa.Numeric(20, 8), nullable=True),
        sa.Column("vol", sa.Numeric(20, 4), nullable=True),
        sa.Column("amount", sa.Numeric(20, 4), nullable=True),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("ts_code", "trade_date"),
    )
    _create_hypertable("ts_daily_quotes", "trade_date")
    op.create_index("idx_ts_daily_quotes_date", "ts_daily_quotes", ["trade_date"])

    op.create_table(
        "ts_daily_basic",
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("pe_ttm", sa.Numeric(20, 8), nullable=True),
        sa.Column("pb", sa.Numeric(20, 8), nullable=True),
        sa.Column("ps_ttm", sa.Numeric(20, 8), nullable=True),
        sa.Column("total_mv", sa.Numeric(20, 4), nullable=True),
        sa.Column("circ_mv", sa.Numeric(20, 4), nullable=True),
        sa.Column("turnover_rate", sa.Numeric(20, 8), nullable=True),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("ts_code", "trade_date"),
    )
    _create_hypertable("ts_daily_basic", "trade_date")

    op.create_table(
        "ts_adj_factors",
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("adj_factor", sa.Numeric(20, 8), nullable=True),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("ts_code", "trade_date"),
    )
    _create_hypertable("ts_adj_factors", "trade_date")

    op.create_table(
        "ts_fund_daily",
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(20, 4), nullable=True),
        sa.Column("high", sa.Numeric(20, 4), nullable=True),
        sa.Column("low", sa.Numeric(20, 4), nullable=True),
        sa.Column("close", sa.Numeric(20, 4), nullable=True),
        sa.Column("pct_chg", sa.Numeric(20, 8), nullable=True),
        sa.Column("vol", sa.Numeric(20, 4), nullable=True),
        sa.Column("amount", sa.Numeric(20, 4), nullable=True),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("ts_code", "trade_date"),
    )
    _create_hypertable("ts_fund_daily", "trade_date")

    op.create_table(
        "ts_factor_snapshots",
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("factor_date", sa.Date(), nullable=False),
        sa.Column("factor_name", sa.String(length=80), nullable=False),
        sa.Column("factor_value", sa.Numeric(24, 8), nullable=True),
        sa.Column("source", sa.String(length=80), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("ts_code", "factor_date", "factor_name"),
    )
    _create_hypertable("ts_factor_snapshots", "factor_date")

    op.create_table(
        "ts_event_returns",
        sa.Column("event_id", sa.String(length=120), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        sa.Column("return_pct", sa.Numeric(20, 8), nullable=True),
        sa.Column("volume_change_pct", sa.Numeric(20, 8), nullable=True),
        sa.Column("verdict", sa.String(length=40), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("ingest_batch_id", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("event_id", "ts_code", "event_time", "horizon_days"),
    )
    _create_hypertable("ts_event_returns", "event_time")


def downgrade() -> None:
    for table in [
        "ts_event_returns",
        "ts_factor_snapshots",
        "ts_fund_daily",
        "ts_adj_factors",
        "ts_daily_basic",
        "ts_daily_quotes",
        "event_records",
        "news_articles",
        "report_documents",
        "account_cash_flows",
        "account_trades",
        "account_positions",
        "investment_accounts",
        "app_users",
        "migration_store_adapters",
        "migration_reconciliation_checks",
        "migration_table_contracts",
    ]:
        op.drop_table(table)
