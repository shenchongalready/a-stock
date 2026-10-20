"""task retry timeout controls

Revision ID: 20260607_002
Revises: 20260606_001
Create Date: 2026-06-07
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260607_002"
down_revision = "20260606_001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("task_runs", sa.Column("max_retries", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("task_runs", sa.Column("retry_delay_seconds", sa.Integer(), nullable=False, server_default="30"))
    op.add_column("task_runs", sa.Column("timeout_seconds", sa.Integer(), nullable=True))
    op.add_column("task_runs", sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("task_runs", sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("ck_task_runs_max_retries", "task_runs", "max_retries >= 0")
    op.create_check_constraint("ck_task_runs_retry_delay_seconds", "task_runs", "retry_delay_seconds >= 0")
    op.create_check_constraint(
        "ck_task_runs_timeout_seconds",
        "task_runs",
        "timeout_seconds IS NULL OR timeout_seconds > 0",
    )
    op.create_index("idx_task_runs_deadline_status", "task_runs", ["status", "deadline_at"])


def downgrade() -> None:
    op.drop_index("idx_task_runs_deadline_status", table_name="task_runs")
    op.drop_constraint("ck_task_runs_timeout_seconds", "task_runs", type_="check")
    op.drop_constraint("ck_task_runs_retry_delay_seconds", "task_runs", type_="check")
    op.drop_constraint("ck_task_runs_max_retries", "task_runs", type_="check")
    op.drop_column("task_runs", "last_heartbeat_at")
    op.drop_column("task_runs", "deadline_at")
    op.drop_column("task_runs", "timeout_seconds")
    op.drop_column("task_runs", "retry_delay_seconds")
    op.drop_column("task_runs", "max_retries")
