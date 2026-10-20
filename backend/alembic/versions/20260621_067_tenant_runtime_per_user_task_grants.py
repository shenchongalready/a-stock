"""Tenant runtime grants for scoped per-user tasks.

Revision ID: 20260621_067
Revises: 20260621_066
Create Date: 2026-06-21
"""

from __future__ import annotations

from alembic import op


revision = "20260621_067"
down_revision = "20260621_066"
branch_labels = None
depends_on = None


APP_ROLE = "a_stock_app"

PER_USER_TASK_GRANTS = (
    ("import_batches", "SELECT, INSERT, UPDATE"),
    ("trade_reviews", "SELECT, INSERT"),
    ("shadow_accounts", "INSERT"),
)


def _role_sql(role_name: str) -> str:
    if role_name != APP_ROLE:
        raise ValueError(f"unexpected role: {role_name!r}")
    return f'"{role_name}"'


def _table_sql(table_name: str) -> str:
    allowed = {name for name, _ in PER_USER_TASK_GRANTS}
    if table_name not in allowed:
        raise ValueError(f"unexpected table: {table_name!r}")
    return f'"{table_name}"'


def upgrade() -> None:
    app = _role_sql(APP_ROLE)
    for table_name, privileges in PER_USER_TASK_GRANTS:
        op.execute(f"GRANT {privileges} ON TABLE {_table_sql(table_name)} TO {app}")


def downgrade() -> None:
    app = _role_sql(APP_ROLE)
    for table_name, privileges in PER_USER_TASK_GRANTS:
        op.execute(f"REVOKE {privileges} ON TABLE {_table_sql(table_name)} FROM {app}")
