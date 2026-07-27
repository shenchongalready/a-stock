"""Tenant isolation system-row RLS write checks.

Revision ID: 20260621_066
Revises: 20260621_065
Create Date: 2026-06-21
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text


revision = "20260621_066"
down_revision = "20260621_065"
branch_labels = None
depends_on = None


POLICY_NAME = "tenant_isolation_policy"
TENANT_USER_EXPR = "NULLIF(current_setting('app.current_user_id', true), '')::bigint"

SYSTEM_ROW_TABLES = (
    "reports",
    "themes",
    "system_recommendations",
    "llm_calls",
    "notification_logs",
    "external_call_audits",
    "llm_usage_records",
)


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            text("SELECT to_regclass(:table_name) IS NOT NULL"),
            {"table_name": f"public.{table_name}"},
        ).scalar()
    )


def _recreate_policy(table_name: str, *, with_check: bool) -> None:
    if not _table_exists(table_name):
        raise RuntimeError(f"{table_name} does not exist; aborting tenant RLS policy migration")
    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON {table_name}")
    check_clause = f" WITH CHECK (user_id = {TENANT_USER_EXPR})" if with_check else ""
    op.execute(
        f"""
        CREATE POLICY {POLICY_NAME} ON {table_name}
        USING (user_id = {TENANT_USER_EXPR} OR user_id IS NULL){check_clause}
        """
    )
    op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY")


def upgrade() -> None:
    for table_name in SYSTEM_ROW_TABLES:
        _recreate_policy(table_name, with_check=True)


def downgrade() -> None:
    for table_name in SYSTEM_ROW_TABLES:
        _recreate_policy(table_name, with_check=False)
