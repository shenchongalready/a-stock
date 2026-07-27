"""Add advisory-only portfolio optimizer snapshots.

Revision ID: 20260619_056
Revises: 20260618_055
Create Date: 2026-06-19
"""

from __future__ import annotations

from alembic import op


revision = "20260619_056"
down_revision = "20260618_055"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS portfolio_advisory_snapshots_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS portfolio_advisory_snapshots (
            id BIGINT PRIMARY KEY DEFAULT nextval('portfolio_advisory_snapshots_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT,
            portfolio_id BIGINT,
            as_of DATE NOT NULL,
            benchmark_index_code VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            feasibility_status VARCHAR NOT NULL,
            target_weights JSONB NOT NULL DEFAULT '[]'::jsonb,
            rebalance_plan JSONB NOT NULL DEFAULT '[]'::jsonb,
            risk_decomposition JSONB NOT NULL DEFAULT '{}'::jsonb,
            active_exposure JSONB NOT NULL DEFAULT '{}'::jsonb,
            result_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            settings_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            missing JSONB NOT NULL DEFAULT '{}'::jsonb,
            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
            execution_guard JSONB NOT NULL DEFAULT '{"advisory_only": true}'::jsonb,
            audit_id VARCHAR,
            advisory_only BOOLEAN NOT NULL DEFAULT TRUE,
            execution_status VARCHAR NOT NULL DEFAULT 'NOT_EXECUTABLE',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolio_advisory_snapshot_audit
        ON portfolio_advisory_snapshots(audit_id)
        WHERE audit_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_portfolio_advisory_snapshots_user_date
        ON portfolio_advisory_snapshots(user_id, as_of DESC, created_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_portfolio_advisory_snapshots_portfolio_date
        ON portfolio_advisory_snapshots(portfolio_id, as_of DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_portfolio_advisory_snapshots_portfolio_date")
    op.execute("DROP INDEX IF EXISTS idx_portfolio_advisory_snapshots_user_date")
    op.execute("DROP INDEX IF EXISTS uq_portfolio_advisory_snapshot_audit")
    op.execute("DROP TABLE IF EXISTS portfolio_advisory_snapshots")
    op.execute("DROP SEQUENCE IF EXISTS portfolio_advisory_snapshots_id_seq")
