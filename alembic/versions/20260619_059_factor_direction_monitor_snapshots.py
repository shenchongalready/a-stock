"""Add factor direction monitor read-only snapshots.

Revision ID: 20260619_059
Revises: 20260619_058
Create Date: 2026-06-19
"""

from __future__ import annotations

from alembic import op


revision = "20260619_059"
down_revision = "20260619_058"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS factor_direction_monitor_snapshots_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS factor_direction_monitor_snapshots (
            id BIGINT PRIMARY KEY DEFAULT nextval('factor_direction_monitor_snapshots_id_seq'),
            as_of DATE NOT NULL,
            status VARCHAR NOT NULL,
            direction_report JSONB NOT NULL DEFAULT '{}'::jsonb,
            economic_explanation JSONB NOT NULL DEFAULT '{}'::jsonb,
            orthogonality_verdict JSONB NOT NULL DEFAULT '{}'::jsonb,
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
        CREATE UNIQUE INDEX IF NOT EXISTS uq_factor_direction_monitor_snapshot_audit
        ON factor_direction_monitor_snapshots(audit_id)
        WHERE audit_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_factor_direction_monitor_snapshots_as_of
        ON factor_direction_monitor_snapshots(as_of DESC, created_at DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_factor_direction_monitor_snapshots_as_of")
    op.execute("DROP INDEX IF EXISTS uq_factor_direction_monitor_snapshot_audit")
    op.execute("DROP TABLE IF EXISTS factor_direction_monitor_snapshots")
    op.execute("DROP SEQUENCE IF EXISTS factor_direction_monitor_snapshots_id_seq")
