"""Add scheduler slot claims and owner fencing to job_runs.

Revision ID: 20260718_105
Revises: 20260718_104
Create Date: 2026-07-18

Historical rows are intentionally left with NULL slot/owner/token metadata.

★ downgrade LOSSY: dropping these columns permanently removes scheduler slot
identity and owner fencing metadata.  The downgrade therefore requires an
explicit operator confirmation.
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op


revision: str = "20260718_105"
down_revision: str | None = "20260718_104"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "job_runs",
        sa.Column("scheduled_slot", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "job_runs",
        sa.Column("owner_id", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "job_runs",
        sa.Column("claim_token", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "uq_job_runs_cron_slot",
        "job_runs",
        ["job_name", "scheduled_slot"],
        unique=True,
        postgresql_where=sa.text("triggered_by = 'cron' AND scheduled_slot IS NOT NULL"),
    )
    op.execute("ANALYZE job_runs")


def downgrade() -> None:
    """LOSSY: scheduler slot and owner fencing metadata cannot be restored."""
    if os.environ.get("ALLOW_LOSSY_DOWNGRADE_105") != "1":
        raise RuntimeError(
            "20260718_105 downgrade is LOSSY - it drops scheduler slot and owner fencing metadata. "
            "Set ALLOW_LOSSY_DOWNGRADE_105=1 to proceed."
        )
    op.drop_index("uq_job_runs_cron_slot", table_name="job_runs")
    op.drop_column("job_runs", "claim_token")
    op.drop_column("job_runs", "owner_id")
    op.drop_column("job_runs", "scheduled_slot")
