"""Tenant isolation private table user_id NOT NULL hardening.

Revision ID: 20260621_062
Revises: 20260619_061
Create Date: 2026-06-21
"""

from __future__ import annotations

import re

from alembic import op
from sqlalchemy import text


revision = "20260621_062"
down_revision = "20260619_061"
branch_labels = None
depends_on = None


STRICT_PRIVATE_USER_ID_TABLES = (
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

# Only columns that were nullable before this migration are loosened on downgrade.
ROLLBACK_NULLABLE_USER_ID_TABLES = (
    "watchlist",
    "watchlist_groups",
    "trade_plans",
    "alert_rules",
    "action_queue",
    "report_documents",
)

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


def _require_table_and_user_id(table_name: str) -> None:
    bind = op.get_bind()
    row = bind.execute(
        text(
            """
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = :table_name
              AND column_name = 'user_id'
            """
        ),
        {"table_name": table_name},
    ).first()
    if row is None:
        raise RuntimeError(f"{table_name}.user_id does not exist; aborting tenant isolation migration")


def _set_user_id_not_null(table_name: str) -> None:
    if not _table_exists(table_name):
        raise RuntimeError(f"{table_name} does not exist; aborting tenant isolation migration")
    _require_table_and_user_id(table_name)

    bind = op.get_bind()
    table_sql = _quote_ident(table_name)
    null_count = int(
        bind.execute(text(f"SELECT COUNT(*) FROM {table_sql} WHERE user_id IS NULL")).scalar() or 0
    )
    if null_count:
        raise RuntimeError(
            f"{table_name}.user_id has {null_count} NULL rows; refusing to set NOT NULL silently"
        )
    op.execute(f"ALTER TABLE {table_sql} ALTER COLUMN user_id SET NOT NULL")


def _drop_user_id_not_null_if_present(table_name: str) -> None:
    if not _table_exists(table_name):
        return
    _require_table_and_user_id(table_name)
    op.execute(f"ALTER TABLE {_quote_ident(table_name)} ALTER COLUMN user_id DROP NOT NULL")


def upgrade() -> None:
    # These pre-launch cache rows have no owning account and are rebuildable; keeping
    # them as "system" rows would widen visibility in the future RLS policy.
    if _table_exists("report_input_snapshots"):
        op.execute("DELETE FROM report_input_snapshots WHERE account_id = 0")

    for table_name in STRICT_PRIVATE_USER_ID_TABLES:
        _set_user_id_not_null(table_name)


def downgrade() -> None:
    for table_name in ROLLBACK_NULLABLE_USER_ID_TABLES:
        _drop_user_id_not_null_if_present(table_name)
    # Deleted report_input_snapshots rows are rebuildable cache snapshots and are not restored.
