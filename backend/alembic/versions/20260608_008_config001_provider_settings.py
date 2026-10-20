"""CONFIG-001 provider settings and user LLM profiles."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260608_008"
down_revision = "20260608_007"
branch_labels = None
depends_on = None

JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "system_provider_settings",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("provider_key", sa.String(length=80), nullable=False),
        sa.Column("provider_type", sa.String(length=40), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("base_url", sa.String(length=500), nullable=True),
        sa.Column("encrypted_secret", sa.Text(), nullable=True),
        sa.Column("secret_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("settings", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("test_status", sa.String(length=40), nullable=True),
        sa.Column("test_error", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by_user_id", sa.BigInteger(), sa.ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_system_provider_settings_key", "system_provider_settings", ["provider_key"], unique=True)

    op.create_table(
        "llm_profiles",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("app_users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("provider_kind", sa.String(length=40), nullable=False),
        sa.Column("base_url", sa.String(length=500), nullable=False),
        sa.Column("model", sa.String(length=160), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=True),
        sa.Column("secret_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("test_status", sa.String(length=40), nullable=True),
        sa.Column("test_error", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_llm_profiles_user", "llm_profiles", ["user_id", "enabled"])
    op.create_index(
        "uq_llm_profiles_default_per_user",
        "llm_profiles",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_default IS TRUE"),
    )

    op.create_table(
        "external_call_audits",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("app_users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider", sa.String(length=120), nullable=True),
        sa.Column("profile_id", sa.BigInteger(), sa.ForeignKey("llm_profiles.id", ondelete="SET NULL"), nullable=True),
        sa.Column("task_type", sa.String(length=120), nullable=False),
        sa.Column("model", sa.String(length=160), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("error_class", sa.String(length=120), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_external_call_audits_user_created", "external_call_audits", ["user_id", "created_at"])
    op.create_index("idx_external_call_audits_task_status", "external_call_audits", ["task_type", "status"])


def downgrade() -> None:
    op.drop_index("idx_external_call_audits_task_status", table_name="external_call_audits")
    op.drop_index("idx_external_call_audits_user_created", table_name="external_call_audits")
    op.drop_table("external_call_audits")
    op.drop_index("uq_llm_profiles_default_per_user", table_name="llm_profiles")
    op.drop_index("idx_llm_profiles_user", table_name="llm_profiles")
    op.drop_table("llm_profiles")
    op.drop_index("uq_system_provider_settings_key", table_name="system_provider_settings")
    op.drop_table("system_provider_settings")
