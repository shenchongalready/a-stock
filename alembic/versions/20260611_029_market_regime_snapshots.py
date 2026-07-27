"""PERF market regime snapshot cache."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260611_029"
down_revision = "20260611_028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "market_regime_snapshots",
        sa.Column("data_latest_date", sa.Date(), nullable=False),
        sa.Column("scope", sa.String(length=40), nullable=False, server_default="all_market"),
        sa.Column("query_version", sa.String(length=40), nullable=False, server_default="v1"),
        sa.Column("sample_policy", sa.String(length=80), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("data_latest_date", "scope", "query_version", name="pk_market_regime_snapshots"),
    )
    op.create_index("idx_market_regime_snapshots_generated", "market_regime_snapshots", ["generated_at"])


def downgrade() -> None:
    op.drop_index("idx_market_regime_snapshots_generated", table_name="market_regime_snapshots")
    op.drop_table("market_regime_snapshots")
