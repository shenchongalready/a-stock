"""AUTH-001 identity, sessions, invites, and audit tables."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260607_004"
down_revision = "20260607_003"
branch_labels = None
depends_on = None

JSONB_EMPTY = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.add_column("app_users", sa.Column("password_hash", sa.String(length=320), nullable=True))
    op.add_column("app_users", sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("app_users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("app_users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("app_users", sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("app_users", sa.Column("settings", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY))
    op.create_index("idx_app_users_role_status", "app_users", ["role", "status"])

    op.create_table(
        "registration_invites",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("code_hash", sa.String(length=128), nullable=False),
        sa.Column("label", sa.String(length=160), nullable=True),
        sa.Column("role", sa.String(length=40), nullable=False, server_default="USER"),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
    )
    op.create_index("uq_registration_invites_code_hash", "registration_invites", ["code_hash"], unique=True)
    op.create_index("idx_registration_invites_active", "registration_invites", ["revoked_at", "expires_at"])

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("session_hash", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=120), nullable=True),
        sa.Column("ip_address", sa.String(length=80), nullable=True),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.Column("device_label", sa.String(length=160), nullable=True),
    )
    op.create_index("uq_auth_sessions_session_hash", "auth_sessions", ["session_hash"], unique=True)
    op.create_index("idx_auth_sessions_user_active", "auth_sessions", ["user_id", "revoked_at", "idle_expires_at"])

    op.create_table(
        "auth_api_tokens",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.String(length=80)), nullable=False, server_default=sa.text("ARRAY['self:read']::varchar[]")),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_auth_api_tokens_token_hash", "auth_api_tokens", ["token_hash"], unique=True)
    op.create_index("idx_auth_api_tokens_user", "auth_api_tokens", ["user_id", "revoked_at"])

    op.create_table(
        "auth_audit_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=True),
        sa.Column("target_user_id", sa.BigInteger(), nullable=True),
        sa.Column("action", sa.String(length=120), nullable=False),
        sa.Column("result", sa.String(length=40), nullable=False, server_default="OK"),
        sa.Column("ip_address", sa.String(length=80), nullable=True),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_auth_audit_logs_created", "auth_audit_logs", ["created_at"])
    op.create_index("idx_auth_audit_logs_actor", "auth_audit_logs", ["actor_user_id", "created_at"])

    op.create_table(
        "password_reset_codes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("code_hash", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("uq_password_reset_codes_code_hash", "password_reset_codes", ["code_hash"], unique=True)
    op.create_index("idx_password_reset_codes_user", "password_reset_codes", ["user_id", "expires_at"])


def downgrade() -> None:
    op.drop_table("password_reset_codes")
    op.drop_table("auth_audit_logs")
    op.drop_table("auth_api_tokens")
    op.drop_table("auth_sessions")
    op.drop_table("registration_invites")
    op.drop_index("idx_app_users_role_status", table_name="app_users")
    op.drop_column("app_users", "settings")
    op.drop_column("app_users", "failed_login_count")
    op.drop_column("app_users", "locked_until")
    op.drop_column("app_users", "last_login_at")
    op.drop_column("app_users", "password_changed_at")
    op.drop_column("app_users", "password_hash")
