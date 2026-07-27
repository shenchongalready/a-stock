"""Add read-only attribution report snapshots.

Revision ID: 20260619_058
Revises: 20260619_057
Create Date: 2026-06-19
"""

from __future__ import annotations

from alembic import op


revision = "20260619_058"
down_revision = "20260619_057"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS attribution_report_snapshots_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS attribution_report_snapshots (
            id BIGINT PRIMARY KEY DEFAULT nextval('attribution_report_snapshots_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT,
            portfolio_id BIGINT,
            start_date DATE NOT NULL,
            end_date DATE NOT NULL,
            benchmark_index_code VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            period_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
            periods JSONB NOT NULL DEFAULT '[]'::jsonb,
            linked_attribution JSONB NOT NULL DEFAULT '{}'::jsonb,
            risk_decomposition JSONB NOT NULL DEFAULT '[]'::jsonb,
            reconciliation JSONB NOT NULL DEFAULT '{}'::jsonb,
            report_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            missing JSONB NOT NULL DEFAULT '{}'::jsonb,
            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
            execution_guard JSONB NOT NULL DEFAULT '{"read_only": true}'::jsonb,
            audit_id VARCHAR,
            read_only BOOLEAN NOT NULL DEFAULT TRUE,
            execution_status VARCHAR NOT NULL DEFAULT 'READ_ONLY_NOT_EXECUTABLE',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_attribution_report_snapshot_audit
        ON attribution_report_snapshots(audit_id)
        WHERE audit_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_attribution_report_snapshots_user_date
        ON attribution_report_snapshots(user_id, start_date DESC, end_date DESC, created_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_attribution_report_snapshots_portfolio_date
        ON attribution_report_snapshots(portfolio_id, start_date DESC, end_date DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_attribution_report_snapshots_portfolio_date")
    op.execute("DROP INDEX IF EXISTS idx_attribution_report_snapshots_user_date")
    op.execute("DROP INDEX IF EXISTS uq_attribution_report_snapshot_audit")
    op.execute("DROP TABLE IF EXISTS attribution_report_snapshots")
    op.execute("DROP SEQUENCE IF EXISTS attribution_report_snapshots_id_seq")
