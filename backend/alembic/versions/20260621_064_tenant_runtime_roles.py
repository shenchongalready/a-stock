"""Tenant isolation runtime/job roles and grant matrix.

Revision ID: 20260621_064
Revises: 20260621_063
Create Date: 2026-06-21
"""

from __future__ import annotations

import os

from alembic import op
from sqlalchemy import text


revision = "20260621_064"
down_revision = "20260621_063"
branch_labels = None
depends_on = None


APP_ROLE = "a_stock_app"
JOB_ROLE = "a_stock_job"

APP_INSERT_REVOKE_TABLES = (
    "reports",
    "action_queue",
    "shadow_accounts",
    "report_documents",
)

APP_NO_PRIVILEGE_TABLES = (
    "trade_reviews",
    "import_batches",
    "portfolio_advisory_snapshots",
    "attribution_report_snapshots",
)


def _role_sql(role_name: str) -> str:
    if role_name not in {APP_ROLE, JOB_ROLE}:
        raise ValueError(f"unexpected role: {role_name!r}")
    return f'"{role_name}"'


def _table_sql(table_name: str) -> str:
    allowed = set(APP_INSERT_REVOKE_TABLES) | set(APP_NO_PRIVILEGE_TABLES)
    if table_name not in allowed:
        raise ValueError(f"unexpected table: {table_name!r}")
    return f'"{table_name}"'


def _role_exists(role_name: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            text("SELECT 1 FROM pg_roles WHERE rolname = :role_name"),
            {"role_name": role_name},
        ).first()
    )


def _ensure_role(role_name: str, *, bypass_rls: bool, password_env: str) -> None:
    role = _role_sql(role_name)
    if not _role_exists(role_name):
        op.execute(f"CREATE ROLE {role}")

    password = os.getenv(password_env)
    login_clause = "LOGIN" if password else "NOLOGIN"
    bypass_clause = "BYPASSRLS" if bypass_rls else "NOBYPASSRLS"
    op.execute(
        f"ALTER ROLE {role} WITH NOSUPERUSER {bypass_clause} "
        f"NOCREATEDB NOCREATEROLE {login_clause}"
    )
    if password:
        op.get_bind().execute(text(f"ALTER ROLE {role} PASSWORD :password"), {"password": password})


def _grant_matrix() -> None:
    app = _role_sql(APP_ROLE)
    job = _role_sql(JOB_ROLE)

    op.execute(f"GRANT USAGE ON SCHEMA public TO {app}")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {job}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {app}")
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {job}")

    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {job}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app}")

    for table_name in APP_INSERT_REVOKE_TABLES:
        op.execute(f"REVOKE INSERT ON TABLE {_table_sql(table_name)} FROM {app}")

    for table_name in APP_NO_PRIVILEGE_TABLES:
        op.execute(f"REVOKE ALL PRIVILEGES ON TABLE {_table_sql(table_name)} FROM {app}")


def _drop_role_if_exists(role_name: str) -> None:
    if not _role_exists(role_name):
        return
    role = _role_sql(role_name)
    op.execute(f"DROP OWNED BY {role}")
    op.execute(f"DROP ROLE IF EXISTS {role}")


def upgrade() -> None:
    _ensure_role(APP_ROLE, bypass_rls=False, password_env="POSTGRES_APP_PASSWORD")
    _ensure_role(JOB_ROLE, bypass_rls=True, password_env="POSTGRES_JOB_PASSWORD")
    _grant_matrix()


def downgrade() -> None:
    _drop_role_if_exists(APP_ROLE)
    _drop_role_if_exists(JOB_ROLE)
