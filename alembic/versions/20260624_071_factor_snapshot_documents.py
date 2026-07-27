"""PM-3b sub-item 1: factor_snapshot_documents — full FactorSnapshot doc for /factors read-from-snapshot.

Materialized read view for the composite factor snapshot. Stores the COMPLETE
``compute_factor_snapshot`` output (jsonable_encoder form) as a JSONB document so
``/analytics/stocks/{ts_code}/factors`` can serve a byte-equivalent snapshot read
instead of a per-request ~11-SELECT live compute. The long-format
``ts_factor_snapshots`` is retained for factor-history analysis; this table is the
read-path materialization only.

PK ``(ts_code, factor_date)``. ``data_as_of`` = the synced trade date the snapshot
is computed for (freshness anchor; compared against ``latest_dataset_dates`` to
derive fresh/stale). Plain Postgres table (NOT a hypertable — point-lookup by PK,
small per-stock cardinality).

Revision ID: 20260624_071
Revises: 20260622_070
Create Date: 2026-06-24
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260624_071"
down_revision = "20260622_070"
branch_labels = None
depends_on = None

JSONB_EMPTY = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "factor_snapshot_documents",
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("factor_date", sa.Date(), nullable=False),
        sa.Column("data_as_of", sa.Date(), nullable=False),
        sa.Column("document", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("ts_code", "factor_date"),
    )


def downgrade() -> None:
    op.drop_table("factor_snapshot_documents")
