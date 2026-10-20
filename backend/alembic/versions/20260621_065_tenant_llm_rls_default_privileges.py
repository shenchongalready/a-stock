"""Tenant isolation LLM usage RLS and default privileges.

Revision ID: 20260621_065
Revises: 20260621_064
Create Date: 2026-06-21
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import text


revision = "20260621_065"
down_revision = "20260621_064"
branch_labels = None
depends_on = None


POLICY_NAME = "tenant_isolation_policy"
TENANT_USER_EXPR = "NULLIF(current_setting('app.current_user_id', true), '')::bigint"
APP_ROLE = "a_stock_app"
JOB_ROLE = "a_stock_job"
OWNER_ROLE = "a_stock"


def _table_exists(table_name: str) -> bool:
    bind = op.get_bind()
    return bool(
        bind.execute(
            text("SELECT to_regclass(:table_name) IS NOT NULL"),
            {"table_name": f"public.{table_name}"},
        ).scalar()
    )


def _enable_llm_usage_rls() -> None:
    if not _table_exists("llm_usage_records"):
        raise RuntimeError("llm_usage_records does not exist; aborting tenant RLS migration")
    op.execute("SELECT remove_compression_policy('llm_usage_records', if_exists => TRUE)")
    op.execute("ALTER TABLE llm_usage_records SET (timescaledb.compress = false)")
    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON llm_usage_records")
    op.execute(
        f"""
        CREATE POLICY {POLICY_NAME} ON llm_usage_records
        USING (user_id = {TENANT_USER_EXPR} OR user_id IS NULL)
        """
    )
    op.execute("ALTER TABLE llm_usage_records ENABLE ROW LEVEL SECURITY")


def _disable_llm_usage_rls() -> None:
    if not _table_exists("llm_usage_records"):
        return
    op.execute(f"DROP POLICY IF EXISTS {POLICY_NAME} ON llm_usage_records")
    op.execute("ALTER TABLE llm_usage_records DISABLE ROW LEVEL SECURITY")
    op.execute(
        """
        ALTER TABLE llm_usage_records SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'feature,model,status',
            timescaledb.compress_orderby = 'occurred_at DESC'
        )
        """
    )
    op.execute("SELECT add_compression_policy('llm_usage_records', INTERVAL '7 days', if_not_exists => TRUE)")


def _grant_default_privileges() -> None:
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {JOB_ROLE}
        """
    )
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}
        """
    )
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        GRANT USAGE, SELECT ON SEQUENCES TO {JOB_ROLE}
        """
    )
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}
        """
    )


def _revoke_default_privileges() -> None:
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {APP_ROLE}
        """
    )
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM {JOB_ROLE}
        """
    )
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        REVOKE USAGE, SELECT ON SEQUENCES FROM {APP_ROLE}
        """
    )
    op.execute(
        f"""
        ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER_ROLE} IN SCHEMA public
        REVOKE USAGE, SELECT ON SEQUENCES FROM {JOB_ROLE}
        """
    )


def upgrade() -> None:
    _enable_llm_usage_rls()
    _grant_default_privileges()


def downgrade() -> None:
    _revoke_default_privileges()
    _disable_llm_usage_rls()
