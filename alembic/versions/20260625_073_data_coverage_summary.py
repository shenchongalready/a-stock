"""PA-5-1-redo Step 2: data_coverage_summary — per-(table, ts_code) coverage materialization.

DM-3 fix (redo). The ``report-readiness/scan`` probes used to run
``COUNT(*)/MIN/MAX FROM ts_daily_quotes/basic/adj_factors WHERE ts_code=?`` per code.
TimescaleDB takes an ``AccessShareLock`` on **every chunk + index** of a hypertable at
*planning* time (measured ``pg_locks relation_locks = 7969``), independent of WHERE /
chunk-exclusion — so the original PA-5-1 ``COUNT→MAX`` + windowing did NOT reduce locks
(Codex live verify, reverted). This redo moves the 3 hypertable probes off the hypertable
entirely: a batch job materializes per-code coverage (earliest/latest/row_count) into this
plain Postgres table, and the probe reads it by PK (a couple of locks, no chunk fan-out).

Plain table (NOT a hypertable): point-lookup by PK ``(table_name, ts_code)``, small
per-(table,code) cardinality (~3 tables × ~5000 codes). ``table_name`` is one of the three
hypertables: ``ts_daily_quotes`` / ``ts_daily_basic`` / ``ts_adj_factors``.

Revision ID: 20260625_073
Revises: 20260625_072
Create Date: 2026-06-25
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260625_073"
down_revision = "20260625_072"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_coverage_summary",
        sa.Column("table_name", sa.Text(), nullable=False),
        sa.Column("ts_code", sa.Text(), nullable=False),
        sa.Column("earliest", sa.Date(), nullable=True),
        sa.Column("latest", sa.Date(), nullable=True),
        sa.Column("row_count", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("table_name", "ts_code"),
    )


def downgrade() -> None:
    op.drop_table("data_coverage_summary")
