"""Add bounded monthly coverage summaries and bootstrap state.

This migration intentionally does not read or aggregate the three TimescaleDB
hypertables.  Historical bootstrap runs later in natural-month transactions.

Revision ID: 20260718_104
Revises: 20260718_103
Create Date: 2026-07-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision: str = "20260718_104"
down_revision: str | None = "20260718_103"
branch_labels: str | None = None
depends_on: str | None = None


_COVERAGE_TABLES = ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")


def upgrade() -> None:
    op.create_table(
        "data_coverage_monthly_summary",
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("bucket_month", sa.Date(), nullable=False),
        sa.Column("ts_code", sa.Text(), nullable=False),
        sa.Column("earliest", sa.Date(), nullable=False),
        sa.Column("latest", sa.Date(), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint(
            "table_name",
            "bucket_month",
            "ts_code",
            name="pk_data_coverage_monthly_summary",
        ),
    )
    op.create_index(
        "idx_data_coverage_monthly_table_code_month",
        "data_coverage_monthly_summary",
        ["table_name", "ts_code", "bucket_month"],
    )
    op.create_table(
        "data_coverage_summary_state",
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("table_name", name="pk_data_coverage_summary_state"),
    )
    state = sa.table(
        "data_coverage_summary_state",
        sa.column("table_name", sa.Text()),
        sa.column("status", sa.Text()),
    )
    op.bulk_insert(
        state,
        [{"table_name": table_name, "status": "PENDING"} for table_name in _COVERAGE_TABLES],
    )


def downgrade() -> None:
    # New tables are rebuildable derivatives; the existing data_coverage_summary is untouched.
    op.drop_table("data_coverage_summary_state")
    op.drop_index(
        "idx_data_coverage_monthly_table_code_month",
        table_name="data_coverage_monthly_summary",
    )
    op.drop_table("data_coverage_monthly_summary")
