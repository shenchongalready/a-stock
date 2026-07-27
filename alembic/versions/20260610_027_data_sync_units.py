"""DATA-RESUME-001 resumable data sync units."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260610_027"
down_revision = "20260610_026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_sync_units",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("task_run_id", sa.BigInteger(), nullable=True),
        sa.Column("group_key", sa.String(length=240), nullable=False),
        sa.Column("dataset", sa.String(length=80), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=True),
        sa.Column("entity_type", sa.String(length=80), nullable=True),
        sa.Column("entity_id", sa.String(length=120), nullable=True),
        sa.Column("window_start", sa.Date(), nullable=True),
        sa.Column("window_end", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("rows_fetched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_written", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("idempotency_key", sa.String(length=300), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.String(length=120), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["task_run_id"], ["task_runs.id"], ondelete="SET NULL"),
        sa.CheckConstraint("status IN ('PENDING', 'RUNNING', 'OK', 'FAILED', 'SKIPPED')", name="ck_data_sync_units_status"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_data_sync_units_attempt_count"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_data_sync_units_max_attempts"),
    )
    op.create_index("uq_data_sync_units_idempotency", "data_sync_units", ["idempotency_key"], unique=True)
    op.create_index("idx_data_sync_units_group_status", "data_sync_units", ["group_key", "status", "id"])
    op.create_index("idx_data_sync_units_dataset_provider", "data_sync_units", ["dataset", "provider", "status"])
    op.create_index("idx_data_sync_units_task_run", "data_sync_units", ["task_run_id", "status"])
    op.create_index("idx_data_sync_units_heartbeat", "data_sync_units", ["status", "heartbeat_at"])


def downgrade() -> None:
    op.drop_index("idx_data_sync_units_heartbeat", table_name="data_sync_units")
    op.drop_index("idx_data_sync_units_task_run", table_name="data_sync_units")
    op.drop_index("idx_data_sync_units_dataset_provider", table_name="data_sync_units")
    op.drop_index("idx_data_sync_units_group_status", table_name="data_sync_units")
    op.drop_index("uq_data_sync_units_idempotency", table_name="data_sync_units")
    op.drop_table("data_sync_units")
