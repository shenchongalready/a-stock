"""PERF report input snapshots."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260611_033"
down_revision = "20260611_032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "report_input_snapshots",
        sa.Column("snapshot_scope", sa.String(length=64), nullable=False),
        sa.Column("query_version", sa.String(length=32), nullable=False),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("latest_trade_date", sa.Date(), nullable=False),
        sa.Column("include_research", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("include_live_flows", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("input_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint(
            "snapshot_scope",
            "query_version",
            "ts_code",
            "account_id",
            "latest_trade_date",
            "include_research",
            "include_live_flows",
            name="pk_report_input_snapshots",
        ),
    )
    op.create_index("idx_report_input_snapshots_stock_generated", "report_input_snapshots", ["ts_code", "generated_at"])
    op.create_index("idx_report_input_snapshots_trade_date", "report_input_snapshots", ["latest_trade_date"])


def downgrade() -> None:
    op.drop_index("idx_report_input_snapshots_trade_date", table_name="report_input_snapshots")
    op.drop_index("idx_report_input_snapshots_stock_generated", table_name="report_input_snapshots")
    op.drop_table("report_input_snapshots")
