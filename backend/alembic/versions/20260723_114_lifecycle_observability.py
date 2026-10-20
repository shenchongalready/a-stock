"""Add bounded provider-health history and terminal sync-unit retention index.

``provider_health_history`` is a rebuildable operational history.  Downgrade
is nevertheless LOSSY because collected observations are discarded; it is
therefore guarded by ``ALLOW_LOSSY_DOWNGRADE_114=1``.

Revision ID: 20260723_114
Revises: 20260722_113
Create Date: 2026-07-23
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260723_114"
down_revision = "20260722_113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The independent, replayable concurrent index must be the first phase.
    # ``autocommit_block`` commits any preceding transaction; placing the
    # canonical table first would strand an unstamped table when this build
    # fails.  PostgreSQL may leave a same-name INVALID relation after a failed
    # concurrent build, so every attempt first drops that relation and then
    # performs an exact fresh build.  Only a successful build advances to the
    # table, policies, ANALYZE statements and revision stamp transaction.
    with op.get_context().autocommit_block():
        op.execute(
            "DROP INDEX CONCURRENTLY IF EXISTS "
            "idx_data_sync_units_terminal_retention"
        )
        op.execute(
            """
            CREATE INDEX CONCURRENTLY idx_data_sync_units_terminal_retention
            ON data_sync_units (updated_at, id)
            WHERE status IN ('OK', 'SKIPPED', 'FAILED')
            """
        )
    op.create_table(
        "provider_health_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_kind", sa.String(length=40), nullable=False),
        sa.Column("source_key", sa.String(length=160), nullable=False),
        sa.Column("dataset", sa.String(length=160), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("sample_size", sa.Integer(), nullable=True),
        sa.Column("query_version", sa.String(length=64), nullable=False),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.PrimaryKeyConstraint("observed_at", "id", name="pk_provider_health_history"),
    )
    op.execute(
        """
        SELECT create_hypertable(
            'provider_health_history',
            'observed_at',
            if_not_exists => TRUE,
            migrate_data => TRUE
        )
        """
    )
    op.create_index(
        "idx_provider_health_history_source_time",
        "provider_health_history",
        ["source_kind", "source_key", sa.text("observed_at DESC")],
    )
    op.execute(
        """
        ALTER TABLE provider_health_history SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'source_kind,source_key',
            timescaledb.compress_orderby = 'observed_at DESC,id DESC'
        )
        """
    )
    op.execute(
        "SELECT add_compression_policy("
        "'provider_health_history', INTERVAL '7 days', if_not_exists => TRUE)"
    )
    op.execute(
        "SELECT add_retention_policy("
        "'provider_health_history', INTERVAL '90 days', if_not_exists => TRUE)"
    )
    op.execute("ANALYZE provider_health_history")
    op.execute("ANALYZE data_sync_units")


def downgrade() -> None:
    """LOSSY: remove rebuildable provider-health observations only by opt-in."""
    if os.getenv("ALLOW_LOSSY_DOWNGRADE_114") != "1":
        raise RuntimeError(
            "LOSSY downgrade blocked: set ALLOW_LOSSY_DOWNGRADE_114=1 "
            "to discard provider_health_history"
        )
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('provider_health_history') IS NOT NULL THEN
                PERFORM remove_retention_policy(
                    'provider_health_history', if_exists => TRUE
                );
                PERFORM remove_compression_policy(
                    'provider_health_history', if_exists => TRUE
                );
            END IF;
        END
        $$;
        """
    )
    op.execute("DROP TABLE IF EXISTS provider_health_history")
    # Commit the rollback-safe history teardown before the independent
    # concurrent drop.  If this last phase fails, a repeated downgrade skips
    # the absent history table and retries only this idempotent statement.
    with op.get_context().autocommit_block():
        op.execute(
            "DROP INDEX CONCURRENTLY IF EXISTS idx_data_sync_units_terminal_retention"
        )
