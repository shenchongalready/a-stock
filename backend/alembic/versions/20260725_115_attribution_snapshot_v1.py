"""Add immutable attribution snapshots and transaction-scoped input generations.

The snapshot payloads and attempt history contain real derived account data.
Downgrade is therefore LOSSY and requires
``ALLOW_LOSSY_DOWNGRADE_115=1``.

Revision ID: 20260725_115
Revises: 20260723_114
Create Date: 2026-07-25
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260725_115"
down_revision: str | None = "20260723_114"
branch_labels = None
depends_on = None


_GLOBAL_INPUT_TABLES = {
    "trade_calendar": "trade_calendar",
    "ts_daily_quotes": "ts_daily_quotes",
    "ts_adj_factors": "ts_adj_factors",
    "index_constituents": "index_constituents",
    "attribution_market_returns": "attribution_market_returns",
    "factor_exposures": "factor_exposures",
    "factor_returns": "factor_returns",
    "specific_returns": "specific_returns",
    "factor_covariance": "factor_covariance",
    "specific_risk": "specific_risk",
}

_GLOBAL_INPUT_BATCHES = {
    "trade_calendar": "market_batch",
    "ts_daily_quotes": "market_batch",
    "ts_adj_factors": "market_batch",
    "index_constituents": "market_batch",
    "attribution_market_returns": "market_batch",
    "factor_exposures": "risk_batch",
    "factor_returns": "risk_batch",
    "specific_returns": "risk_batch",
    "factor_covariance": "risk_batch",
    "specific_risk": "risk_batch",
}
if (
    set(_GLOBAL_INPUT_BATCHES) != set(_GLOBAL_INPUT_TABLES)
    or set(_GLOBAL_INPUT_BATCHES.values()) != {"market_batch", "risk_batch"}
):
    raise RuntimeError(
        "migration 115 global input batches must partition every source domain"
    )


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_investment_accounts_id_user",
        "investment_accounts",
        ["id", "user_id"],
    )
    op.create_table(
        "attribution_input_generations",
        sa.Column("domain", sa.String(length=80), nullable=False),
        sa.Column("scope_key", sa.String(length=200), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("data_as_of", sa.Date(), nullable=True),
        sa.Column("writer_epoch", sa.String(length=64), nullable=True),
        sa.Column("complete", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("domain", "scope_key", name="pk_attribution_input_generations"),
        sa.CheckConstraint("generation >= 0", name="ck_attribution_input_generations_nonnegative"),
    )
    op.create_table(
        "attribution_input_dirty_guards",
        sa.Column("domain", sa.String(length=80), nullable=False),
        sa.Column("scope_key", sa.String(length=200), nullable=False),
        sa.Column("reason", sa.String(length=120), nullable=False),
        sa.Column("dirty_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("domain", "scope_key", name="pk_attribution_input_dirty_guards"),
        sa.ForeignKeyConstraint(
            ["domain", "scope_key"],
            ["attribution_input_generations.domain", "attribution_input_generations.scope_key"],
            name="fk_attribution_input_dirty_generation",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "idx_attribution_input_dirty_due",
        "attribution_input_dirty_guards",
        ["due_at", "domain", "scope_key"],
        postgresql_where=sa.text("cleared_at IS NULL"),
    )
    op.create_table(
        "attribution_snapshot_identities",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("canonical_start_date", sa.Date(), nullable=False),
        sa.Column("canonical_end_date", sa.Date(), nullable=False),
        sa.Column("benchmark_index_code", sa.String(length=24), nullable=False),
        sa.Column("methodology_version", sa.String(length=64), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_attribution_snapshot_identities"),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["investment_accounts.id", "investment_accounts.user_id"],
            name="fk_attribution_snapshot_identity_owner",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "user_id",
            "account_id",
            "canonical_start_date",
            "canonical_end_date",
            "benchmark_index_code",
            "methodology_version",
            name="uq_attribution_snapshot_identity",
        ),
        sa.CheckConstraint(
            "canonical_start_date <= canonical_end_date",
            name="ck_attribution_snapshot_identity_window",
        ),
    )
    op.create_index(
        "idx_attribution_snapshot_identities_owner",
        "attribution_snapshot_identities",
        ["user_id", "account_id", "updated_at"],
    )
    op.create_table(
        "attribution_snapshot_versions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("identity_id", sa.BigInteger(), nullable=False),
        sa.Column("input_version", sa.String(length=64), nullable=False),
        sa.Column("availability", sa.String(length=20), nullable=False),
        sa.Column("data_as_of", sa.Date(), nullable=True),
        sa.Column("internal_result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("public_result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("internal_checksum", sa.String(length=64), nullable=False),
        sa.Column("public_checksum", sa.String(length=64), nullable=False),
        sa.Column(
            "coverage",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_attribution_snapshot_versions"),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["attribution_snapshot_identities.id"],
            name="fk_attribution_snapshot_version_identity",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("identity_id", "input_version", name="uq_attribution_snapshot_version_input"),
        sa.UniqueConstraint("id", "identity_id", name="uq_attribution_snapshot_version_identity"),
        sa.CheckConstraint(
            "availability IN ('complete', 'partial', 'unavailable')",
            name="ck_attribution_snapshot_version_availability",
        ),
    )
    op.create_table(
        "attribution_snapshot_attempts",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("identity_id", sa.BigInteger(), nullable=False),
        sa.Column("task_run_id", sa.BigInteger(), nullable=True),
        sa.Column("input_version", sa.String(length=64), nullable=False),
        sa.Column("run_generation", sa.BigInteger(), nullable=False),
        sa.Column("owner_token", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version_id", sa.BigInteger(), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_reference", sa.String(length=80), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_attribution_snapshot_attempts"),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["attribution_snapshot_identities.id"],
            name="fk_attribution_snapshot_attempt_identity",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_run_id"],
            ["task_runs.id"],
            name="fk_attribution_snapshot_attempt_task",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["attribution_snapshot_versions.id"],
            name="fk_attribution_snapshot_attempt_version",
            ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'cancelled', 'lease_lost')",
            name="ck_attribution_snapshot_attempt_status",
        ),
    )
    op.create_index(
        "idx_attribution_snapshot_attempts_identity_time",
        "attribution_snapshot_attempts",
        ["identity_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "idx_attribution_snapshot_attempts_running_lease",
        "attribution_snapshot_attempts",
        ["lease_expires_at", "id"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "attribution_snapshot_states",
        sa.Column("identity_id", sa.BigInteger(), nullable=False),
        sa.Column("current_version_id", sa.BigInteger(), nullable=True),
        sa.Column("previous_version_id", sa.BigInteger(), nullable=True),
        sa.Column("claim_generation", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("owner_token", sa.String(length=64), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("identity_id", name="pk_attribution_snapshot_states"),
        sa.ForeignKeyConstraint(
            ["identity_id"],
            ["attribution_snapshot_identities.id"],
            name="fk_attribution_snapshot_state_identity",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["current_version_id", "identity_id"],
            ["attribution_snapshot_versions.id", "attribution_snapshot_versions.identity_id"],
            name="fk_attribution_snapshot_state_current_identity",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["previous_version_id", "identity_id"],
            ["attribution_snapshot_versions.id", "attribution_snapshot_versions.identity_id"],
            name="fk_attribution_snapshot_state_previous_identity",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("claim_generation >= 0", name="ck_attribution_snapshot_state_generation"),
    )
    op.create_index(
        "idx_attribution_snapshot_states_running_lease",
        "attribution_snapshot_states",
        ["lease_expires_at", "identity_id"],
        postgresql_where=sa.text("owner_token IS NOT NULL"),
    )
    _install_immutability_guard()
    _install_input_dirty_triggers()
    for table in (
        "attribution_snapshot_identities",
        "attribution_snapshot_versions",
        "attribution_snapshot_states",
        "attribution_snapshot_attempts",
        "attribution_input_generations",
        "attribution_input_dirty_guards",
    ):
        op.execute(f"ANALYZE {table}")


def _install_immutability_guard() -> None:
    _exec_plpgsql_function(
        """
        CREATE OR REPLACE FUNCTION reject_attribution_snapshot_version_update()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'attribution snapshot versions are immutable';
        END
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_attribution_snapshot_versions_immutable
        BEFORE UPDATE ON attribution_snapshot_versions
        FOR EACH ROW EXECUTE FUNCTION reject_attribution_snapshot_version_update()
        """
    )


def _exec_plpgsql_function(sql: str) -> None:
    """Execute function DDL without SQLAlchemy interpreting PL/pgSQL colons."""

    op.get_bind().exec_driver_sql(sql)


def _install_input_dirty_triggers() -> None:
    _exec_plpgsql_function(
        """
        CREATE OR REPLACE FUNCTION mark_attribution_input_dirty(
            input_domain text,
            input_scope text,
            input_reason text
        )
        RETURNS void
        LANGUAGE plpgsql
        AS $$
        BEGIN
            INSERT INTO attribution_input_generations (
                domain, scope_key, generation, complete, updated_at
            )
            VALUES (input_domain, input_scope, 1, FALSE, now())
            ON CONFLICT (domain, scope_key) DO UPDATE SET
                generation = attribution_input_generations.generation + 1,
                writer_epoch = NULL,
                complete = FALSE,
                updated_at = now();

            INSERT INTO attribution_input_dirty_guards (
                domain, scope_key, reason, dirty_at, due_at, cleared_at, updated_at
            )
            VALUES (
                input_domain, input_scope, input_reason, now(), now(), NULL, now()
            )
            ON CONFLICT (domain, scope_key) DO UPDATE SET
                reason = EXCLUDED.reason,
                dirty_at = now(),
                due_at = now(),
                cleared_at = NULL,
                updated_at = now();
        END
        $$;
        """
    )
    _exec_plpgsql_function(
        """
        CREATE OR REPLACE FUNCTION mark_attribution_account_insert_dirty()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE item record;
        BEGIN
            FOR item IN
                SELECT DISTINCT user_id, account_id
                FROM new_rows
                WHERE user_id IS NOT NULL AND account_id IS NOT NULL
            LOOP
                PERFORM mark_attribution_input_dirty(
                    TG_ARGV[0],
                    'user:' || item.user_id::text || ':account:' || item.account_id::text,
                    TG_TABLE_NAME || ':insert'
                );
            END LOOP;
            RETURN NULL;
        END
        $$;
        """
    )
    _exec_plpgsql_function(
        """
        CREATE OR REPLACE FUNCTION mark_attribution_account_update_dirty()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE item record;
        BEGIN
            FOR item IN
                SELECT DISTINCT user_id, account_id
                FROM (
                    SELECT user_id, account_id FROM new_rows
                    UNION
                    SELECT user_id, account_id FROM old_rows
                ) changed
                WHERE user_id IS NOT NULL AND account_id IS NOT NULL
            LOOP
                PERFORM mark_attribution_input_dirty(
                    TG_ARGV[0],
                    'user:' || item.user_id::text || ':account:' || item.account_id::text,
                    TG_TABLE_NAME || ':update'
                );
            END LOOP;
            RETURN NULL;
        END
        $$;
        """
    )
    _exec_plpgsql_function(
        """
        CREATE OR REPLACE FUNCTION mark_attribution_account_delete_dirty()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE item record;
        BEGIN
            FOR item IN
                SELECT DISTINCT user_id, account_id
                FROM old_rows
                WHERE user_id IS NOT NULL AND account_id IS NOT NULL
            LOOP
                PERFORM mark_attribution_input_dirty(
                    TG_ARGV[0],
                    'user:' || item.user_id::text || ':account:' || item.account_id::text,
                    TG_TABLE_NAME || ':delete'
                );
            END LOOP;
            RETURN NULL;
        END
        $$;
        """
    )
    for table in ("account_trades", "account_cash_flows"):
        domain = table
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_attribution_insert
            AFTER INSERT ON {table}
            REFERENCING NEW TABLE AS new_rows
            FOR EACH STATEMENT
            EXECUTE FUNCTION mark_attribution_account_insert_dirty('{domain}')
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_attribution_update
            AFTER UPDATE ON {table}
            REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
            FOR EACH STATEMENT
            EXECUTE FUNCTION mark_attribution_account_update_dirty('{domain}')
            """
        )
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_attribution_delete
            AFTER DELETE ON {table}
            REFERENCING OLD TABLE AS old_rows
            FOR EACH STATEMENT
            EXECUTE FUNCTION mark_attribution_account_delete_dirty('{domain}')
            """
        )
    _exec_plpgsql_function(
        """
        CREATE OR REPLACE FUNCTION mark_attribution_input_batch_pending(
            input_batch text,
            input_reason text
        )
        RETURNS void
        LANGUAGE plpgsql
        AS $$
        DECLARE next_epoch text;
        BEGIN
            next_epoch := input_batch || ':' || txid_current()::text;
            INSERT INTO attribution_input_generations (
                domain, scope_key, generation, writer_epoch, complete, updated_at
            )
            VALUES (input_batch, 'global', 1, next_epoch, FALSE, now())
            ON CONFLICT (domain, scope_key) DO UPDATE SET
                generation = CASE
                    WHEN attribution_input_generations.complete
                        THEN attribution_input_generations.generation + 1
                    ELSE attribution_input_generations.generation
                END,
                writer_epoch = CASE
                    WHEN attribution_input_generations.complete
                         OR attribution_input_generations.writer_epoch IS NULL
                        THEN EXCLUDED.writer_epoch
                    ELSE attribution_input_generations.writer_epoch
                END,
                complete = FALSE,
                updated_at = now();

            INSERT INTO attribution_input_dirty_guards (
                domain, scope_key, reason, dirty_at, due_at, cleared_at, updated_at
            )
            VALUES (
                input_batch, 'global', input_reason, now(), now(), NULL, now()
            )
            ON CONFLICT (domain, scope_key) DO UPDATE SET
                reason = EXCLUDED.reason,
                dirty_at = CASE
                    WHEN attribution_input_dirty_guards.cleared_at IS NOT NULL
                        THEN now()
                    ELSE attribution_input_dirty_guards.dirty_at
                END,
                due_at = now(),
                cleared_at = NULL,
                updated_at = now();
        END
        $$;
        """
    )
    _exec_plpgsql_function(
        """
        CREATE OR REPLACE FUNCTION mark_attribution_global_input_dirty()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NULLIF(TG_ARGV[1], '') IS NOT NULL THEN
                PERFORM mark_attribution_input_batch_pending(
                    TG_ARGV[1], TG_TABLE_NAME || ':' || lower(TG_OP)
                );
            END IF;
            PERFORM mark_attribution_input_dirty(
                TG_ARGV[0], 'global', TG_TABLE_NAME || ':' || lower(TG_OP)
            );
            IF NULLIF(TG_ARGV[1], '') IS NOT NULL THEN
                UPDATE attribution_input_generations member
                SET writer_epoch = batch.writer_epoch,
                    updated_at = now()
                FROM attribution_input_generations batch
                WHERE member.domain = TG_ARGV[0]
                  AND member.scope_key = 'global'
                  AND batch.domain = TG_ARGV[1]
                  AND batch.scope_key = 'global';
            END IF;
            RETURN NULL;
        END
        $$;
        """
    )
    for table, domain in _GLOBAL_INPUT_TABLES.items():
        batch = _GLOBAL_INPUT_BATCHES.get(table, "")
        op.execute(
            f"""
            CREATE TRIGGER trg_{table}_attribution_dirty
            AFTER INSERT OR UPDATE OR DELETE ON {table}
            FOR EACH STATEMENT
            EXECUTE FUNCTION mark_attribution_global_input_dirty('{domain}', '{batch}')
            """
        )


def downgrade() -> None:
    """LOSSY: discard attribution snapshots only with explicit operator consent."""
    if os.getenv("ALLOW_LOSSY_DOWNGRADE_115") != "1":
        raise RuntimeError(
            "LOSSY downgrade blocked: set ALLOW_LOSSY_DOWNGRADE_115=1 "
            "to discard attribution snapshot versions and attempts"
        )
    for table in _GLOBAL_INPUT_TABLES:
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_attribution_dirty ON {table}")
    for table in ("account_trades", "account_cash_flows"):
        for operation in ("insert", "update", "delete"):
            op.execute(
                f"DROP TRIGGER IF EXISTS trg_{table}_attribution_{operation} ON {table}"
            )
    op.execute(
        "DROP TRIGGER IF EXISTS trg_attribution_snapshot_versions_immutable "
        "ON attribution_snapshot_versions"
    )
    for function in (
        "mark_attribution_global_input_dirty()",
        "mark_attribution_input_batch_pending(text, text)",
        "mark_attribution_account_delete_dirty()",
        "mark_attribution_account_update_dirty()",
        "mark_attribution_account_insert_dirty()",
        "mark_attribution_input_dirty(text, text, text)",
        "reject_attribution_snapshot_version_update()",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {function} CASCADE")
    op.drop_table("attribution_snapshot_states")
    op.drop_table("attribution_snapshot_attempts")
    op.drop_table("attribution_snapshot_versions")
    op.drop_table("attribution_snapshot_identities")
    op.drop_table("attribution_input_dirty_guards")
    op.drop_table("attribution_input_generations")
    op.drop_constraint(
        "uq_investment_accounts_id_user",
        "investment_accounts",
        type_="unique",
    )
