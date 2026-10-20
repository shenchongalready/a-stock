"""Tenant isolation RLS policies, enabled but not forced.

Revision ID: 20260621_063
Revises: 20260621_062
Create Date: 2026-06-21
"""

from __future__ import annotations

import re

from alembic import op
from sqlalchemy import text


revision = "20260621_063"
down_revision = "20260621_062"
branch_labels = None
depends_on = None


POLICY_NAME = "tenant_isolation_policy"
TENANT_USER_EXPR = "NULLIF(current_setting('app.current_user_id', true), '')::bigint"

STRICT_PRIVATE_TABLES = (
    "investment_accounts",
    "account_positions",
    "account_trades",
    "account_cash_flows",
    "account_trade_reviews",
    "account_import_batches",
    "research_portfolios",
    "research_portfolio_positions",
    "watchlist",
    "watchlist_groups",
    "trade_plans",
    "alert_rules",
    "action_queue",
    "shadow_accounts",
    "report_documents",
    "portfolio_risk_snapshots",
    "portfolio_advisory_snapshots",
    "attribution_report_snapshots",
    "trade_reviews",
    "import_batches",
    "user_news_states",
)

SYSTEM_ROW_TABLES = (
    "reports",
    "themes",
    "system_recommendations",
    "llm_calls",
    "notification_logs",
    "external_call_audits",
)

# TimescaleDB rejects ENABLE ROW LEVEL SECURITY on compressed/columnstore
# hypertables in this environment. Keep llm_usage_records split out for a
# follow-up strategy instead of silently disabling its compression policy here.
SPLIT_OUT_HYPERTABLE_SYSTEM_ROW_TABLES = ("llm_usage_records",)

DERIVED_TABLE_POLICIES = {
    "account_import_rows": (
        "EXISTS ("
        "SELECT 1 FROM account_import_batches parent "
        f"WHERE parent.id = account_import_rows.batch_id AND parent.user_id = {TENANT_USER_EXPR}"
        ")"
    ),
    "alert_triggers": (
        "EXISTS ("
        "SELECT 1 FROM alert_rules parent "
        f"WHERE parent.id = alert_triggers.rule_id AND parent.user_id = {TENANT_USER_EXPR}"
        ")"
    ),
    "theme_members": (
        "EXISTS ("
        "SELECT 1 FROM themes parent "
        "WHERE parent.id = theme_members.theme_id "
        f"AND (parent.user_id = {TENANT_USER_EXPR} OR parent.user_id IS NULL)"
        ")"
    ),
    "research_portfolio_shares": (
        f"owner_user_id = {TENANT_USER_EXPR} OR shared_with_user_id = {TENANT_USER_EXPR}"
    ),
    "raw_import_records": (
        "EXISTS ("
        "SELECT 1 FROM import_batches parent "
        f"WHERE parent.id = raw_import_records.batch_id AND parent.user_id = {TENANT_USER_EXPR}"
        ")"
    ),
}

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def _quote_ident(identifier: str) -> str:
    if not _IDENT_RE.fullmatch(identifier):
        raise ValueError(f"unsafe SQL identifier: {identifier!r}")
    return f'"{identifier}"'


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            text("SELECT to_regclass(:table_name) IS NOT NULL"),
            {"table_name": f"public.{table_name}"},
        ).scalar()
    )


def _enable_policy(table_name: str, using_expression: str) -> None:
    if not _table_exists(table_name):
        raise RuntimeError(f"{table_name} does not exist; aborting tenant RLS policy migration")
    table_sql = _quote_ident(table_name)
    policy_sql = _quote_ident(POLICY_NAME)
    op.execute(f"DROP POLICY IF EXISTS {policy_sql} ON {table_sql}")
    op.execute(f"CREATE POLICY {policy_sql} ON {table_sql} USING ({using_expression})")
    op.execute(f"ALTER TABLE {table_sql} ENABLE ROW LEVEL SECURITY")


def _disable_policy(table_name: str) -> None:
    if not _table_exists(table_name):
        return
    table_sql = _quote_ident(table_name)
    policy_sql = _quote_ident(POLICY_NAME)
    op.execute(f"DROP POLICY IF EXISTS {policy_sql} ON {table_sql}")
    op.execute(f"ALTER TABLE {table_sql} DISABLE ROW LEVEL SECURITY")


def upgrade() -> None:
    for table_name in STRICT_PRIVATE_TABLES:
        _enable_policy(table_name, f"user_id = {TENANT_USER_EXPR}")

    for table_name in SYSTEM_ROW_TABLES:
        _enable_policy(table_name, f"user_id = {TENANT_USER_EXPR} OR user_id IS NULL")

    for table_name, expression in DERIVED_TABLE_POLICIES.items():
        _enable_policy(table_name, expression)


def downgrade() -> None:
    for table_name in DERIVED_TABLE_POLICIES:
        _disable_policy(table_name)
    for table_name in SYSTEM_ROW_TABLES:
        _disable_policy(table_name)
    for table_name in STRICT_PRIVATE_TABLES:
        _disable_policy(table_name)
