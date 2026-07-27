"""Add active task-run concurrency key for cross-slot single-flight.

Revision ID: 20260716_102
Revises: 20260716_101
Create Date: 2026-07-16

The partial unique index permits the same resource to run again after its prior
task reaches a terminal status, while making Redis strictly an optional fast
gate. ANALYZE is explicit so the new active-key predicate has planner statistics
immediately after deployment.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision: str = "20260716_102"
down_revision: str | None = "20260716_101"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("task_runs", sa.Column("concurrency_key", sa.Text(), nullable=True))
    op.create_index(
        "uq_task_runs_active_concurrency_key",
        "task_runs",
        ["concurrency_key"],
        unique=True,
        postgresql_where=sa.text("concurrency_key IS NOT NULL AND status IN ('queued', 'running')"),
    )
    op.execute("ANALYZE task_runs")


def downgrade() -> None:
    op.drop_index("uq_task_runs_active_concurrency_key", table_name="task_runs")
    op.drop_column("task_runs", "concurrency_key")
