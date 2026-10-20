"""Add LLM usage metering records.

Revision ID: 20260619_061
Revises: 20260619_060
Create Date: 2026-06-19
"""

from __future__ import annotations

from alembic import op


revision = "20260619_061"
down_revision = "20260619_060"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS llm_usage_records_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS llm_usage_records (
            id BIGINT NOT NULL DEFAULT nextval('llm_usage_records_id_seq'),
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            feature VARCHAR(128) NOT NULL,
            provider VARCHAR(128),
            model VARCHAR(128),
            prompt_tokens INTEGER,
            completion_tokens INTEGER,
            total_tokens INTEGER,
            token_status VARCHAR(16) NOT NULL,
            cost_est DECIMAL(20, 8),
            cost_currency VARCHAR(8) NOT NULL DEFAULT 'USD',
            cost_status VARCHAR(16) NOT NULL,
            ts_code VARCHAR(24),
            user_id BIGINT,
            task_type VARCHAR(128),
            task_id VARCHAR(128),
            status VARCHAR(32) NOT NULL,
            latency_ms INTEGER,
            error_class VARCHAR(128),
            error_message VARCHAR,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (occurred_at, id)
        )
        """
    )
    op.execute("SELECT create_hypertable('llm_usage_records', 'occurred_at', if_not_exists => TRUE)")
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_llm_usage_records_feature_time
        ON llm_usage_records(feature, occurred_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_llm_usage_records_user_time
        ON llm_usage_records(user_id, occurred_at DESC)
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_llm_usage_records_model_time
        ON llm_usage_records(model, occurred_at DESC)
        """
    )
    op.execute(
        """
        ALTER TABLE llm_usage_records SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'feature,model,status',
            timescaledb.compress_orderby = 'occurred_at DESC'
        )
        """
    )
    op.execute("SELECT add_compression_policy('llm_usage_records', INTERVAL '7 days', if_not_exists => TRUE)")


def downgrade() -> None:
    op.execute("SELECT remove_compression_policy('llm_usage_records', if_exists => TRUE)")
    op.execute("DROP INDEX IF EXISTS idx_llm_usage_records_model_time")
    op.execute("DROP INDEX IF EXISTS idx_llm_usage_records_user_time")
    op.execute("DROP INDEX IF EXISTS idx_llm_usage_records_feature_time")
    op.execute("DROP TABLE IF EXISTS llm_usage_records")
    op.execute("DROP SEQUENCE IF EXISTS llm_usage_records_id_seq")
