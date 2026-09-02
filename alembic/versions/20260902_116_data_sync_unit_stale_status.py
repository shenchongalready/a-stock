"""Add the reclaimable STALE data-sync-unit status.

Revision ID: 20260902_116
Revises: 20260725_115
Create Date: 2026-09-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision: str = "20260902_116"
down_revision: str | None = "20260725_115"
branch_labels = None
depends_on = None


_OLD_STATUSES = "'PENDING', 'RUNNING', 'OK', 'FAILED', 'SKIPPED'"
_NEW_STATUSES = "'PENDING', 'RUNNING', 'STALE', 'OK', 'FAILED', 'SKIPPED'"


def upgrade() -> None:
    op.drop_constraint(
        "ck_data_sync_units_status",
        "data_sync_units",
        type_="check",
    )
    op.create_check_constraint(
        "ck_data_sync_units_status",
        "data_sync_units",
        f"status IN ({_NEW_STATUSES})",
    )
    op.execute("ANALYZE data_sync_units")


def downgrade() -> None:
    stale_count = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM data_sync_units WHERE status = 'STALE'")
    ).scalar_one()
    if stale_count:
        raise RuntimeError(
            "downgrade blocked: reclaim all STALE data_sync_units before removing "
            "the status constraint"
        )
    op.drop_constraint(
        "ck_data_sync_units_status",
        "data_sync_units",
        type_="check",
    )
    op.create_check_constraint(
        "ck_data_sync_units_status",
        "data_sync_units",
        f"status IN ({_OLD_STATUSES})",
    )
