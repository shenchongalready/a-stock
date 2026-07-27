"""Add system health snapshots.

Revision ID: 20260619_060
Revises: 20260619_059
Create Date: 2026-06-19
"""

from __future__ import annotations

from alembic import op


revision = "20260619_060"
down_revision = "20260619_059"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS system_health_snapshots_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS system_health_snapshots (
            id BIGINT NOT NULL DEFAULT nextval('system_health_snapshots_id_seq'),
            as_of TIMESTAMPTZ NOT NULL,
            status VARCHAR(16) NOT NULL,
            reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
            signals JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (as_of, id)
        )
        """
    )
    op.execute("SELECT create_hypertable('system_health_snapshots', 'as_of', if_not_exists => TRUE)")
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_system_health_snapshots_status_asof
        ON system_health_snapshots(status, as_of DESC)
        """
    )
    op.execute(
        """
        ALTER TABLE system_health_snapshots SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'status',
            timescaledb.compress_orderby = 'as_of DESC'
        )
        """
    )
    op.execute("SELECT add_compression_policy('system_health_snapshots', INTERVAL '7 days', if_not_exists => TRUE)")


def downgrade() -> None:
    op.execute("SELECT remove_compression_policy('system_health_snapshots', if_exists => TRUE)")
    op.execute("DROP INDEX IF EXISTS idx_system_health_snapshots_status_asof")
    op.execute("DROP TABLE IF EXISTS system_health_snapshots")
    op.execute("DROP SEQUENCE IF EXISTS system_health_snapshots_id_seq")
