"""Add execution leases and fencing metadata to task_runs.

Revision ID: 20260719_106
Revises: 20260718_105
Create Date: 2026-07-19

Historical rows are intentionally left without an execution token, worker, or
lease.  The reaper retains its bounded legacy heartbeat/deadline fallback for
those rows until they reach a terminal state.

★ downgrade LOSSY: dropping these columns permanently removes execution
generation and fencing history.  Explicit operator confirmation is required.
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op


revision: str = "20260719_106"
down_revision: str | None = "20260718_105"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("task_runs", sa.Column("execution_token", sa.String(length=64), nullable=True))
    op.add_column("task_runs", sa.Column("worker_id", sa.String(length=160), nullable=True))
    op.add_column("task_runs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "task_runs",
        sa.Column("run_generation", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index(
        "idx_task_runs_running_lease",
        "task_runs",
        ["lease_expires_at", "id"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.execute("ANALYZE task_runs")


def downgrade() -> None:
    """LOSSY: task execution lease and fencing history cannot be restored."""
    if os.environ.get("ALLOW_LOSSY_DOWNGRADE_106") != "1":
        raise RuntimeError(
            "20260719_106 downgrade is LOSSY - it drops task execution lease and fencing metadata. "
            "Set ALLOW_LOSSY_DOWNGRADE_106=1 to proceed."
        )
    op.drop_index("idx_task_runs_running_lease", table_name="task_runs")
    op.drop_column("task_runs", "run_generation")
    op.drop_column("task_runs", "lease_expires_at")
    op.drop_column("task_runs", "worker_id")
    op.drop_column("task_runs", "execution_token")
