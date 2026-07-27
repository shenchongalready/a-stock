"""infra baseline

Revision ID: 20260606_001
Revises:
Create Date: 2026-06-06
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260606_001"
down_revision = None
branch_labels = None
depends_on = None


JSONB_EMPTY = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS unaccent")

    op.create_table(
        "migration_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("batch_key", sa.String(length=160), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False, server_default="duckdb"),
        sa.Column("source_snapshot_path", sa.Text(), nullable=True),
        sa.Column("source_snapshot_sha256", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="planned"),
        sa.Column("summary", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "status IN ('planned', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_migration_batches_status",
        ),
        sa.UniqueConstraint("batch_key", name="uq_migration_batches_batch_key"),
    )
    op.create_index(
        "idx_migration_batches_status_created",
        "migration_batches",
        ["status", "created_at"],
    )

    op.create_table(
        "task_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("task_type", sa.String(length=96), nullable=False),
        sa.Column("queue_name", sa.String(length=64), nullable=False, server_default="default"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("idempotency_key", sa.String(length=200), nullable=True),
        sa.Column("current_stage", sa.String(length=120), nullable=True),
        sa.Column("progress_current", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("progress_total", sa.Integer(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("payload", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column("error_code", sa.String(length=80), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')",
            name="ck_task_runs_status",
        ),
        sa.CheckConstraint("progress_current >= 0", name="ck_task_runs_progress_current"),
        sa.CheckConstraint(
            "progress_total IS NULL OR progress_total >= progress_current",
            name="ck_task_runs_progress_total",
        ),
        sa.CheckConstraint("retry_count >= 0", name="ck_task_runs_retry_count"),
    )
    op.create_index("idx_task_runs_status_created", "task_runs", ["status", "created_at"])
    op.create_index("idx_task_runs_type_status", "task_runs", ["task_type", "status"])
    op.create_index("idx_task_runs_account_created", "task_runs", ["account_id", "created_at"])
    op.create_index(
        "uq_task_runs_idempotency_key",
        "task_runs",
        ["idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_task_runs_idempotency_key", table_name="task_runs")
    op.drop_index("idx_task_runs_account_created", table_name="task_runs")
    op.drop_index("idx_task_runs_type_status", table_name="task_runs")
    op.drop_index("idx_task_runs_status_created", table_name="task_runs")
    op.drop_table("task_runs")
    op.drop_index("idx_migration_batches_status_created", table_name="migration_batches")
    op.drop_table("migration_batches")
