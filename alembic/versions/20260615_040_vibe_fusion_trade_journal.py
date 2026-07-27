"""VIBE-FUSION-001 A4 trade journal generic import tables."""

from __future__ import annotations

from alembic import op


revision = "20260615_040"
down_revision = "20260615_039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS trade_reviews_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS trade_reviews (
            id BIGINT PRIMARY KEY DEFAULT nextval('trade_reviews_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            trade_id BIGINT NOT NULL,
            ts_code VARCHAR NOT NULL,
            review_date DATE NOT NULL DEFAULT CURRENT_DATE,
            mistake_tags VARCHAR,
            lesson VARCHAR,
            next_action VARCHAR,
            score INTEGER,
            llm_summary VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_trade_reviews_trade_id ON trade_reviews(trade_id)")

    op.execute("CREATE SEQUENCE IF NOT EXISTS import_batches_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS import_batches (
            id BIGINT PRIMARY KEY DEFAULT nextval('import_batches_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT,
            source_type VARCHAR NOT NULL,
            file_path VARCHAR,
            status VARCHAR NOT NULL DEFAULT 'PENDING',
            total_count INTEGER NOT NULL DEFAULT 0,
            success_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_import_batches_user ON import_batches(user_id, created_at)")

    op.execute("CREATE SEQUENCE IF NOT EXISTS raw_import_records_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS raw_import_records (
            id BIGINT PRIMARY KEY DEFAULT nextval('raw_import_records_id_seq'),
            batch_id BIGINT NOT NULL,
            row_number INTEGER,
            raw_payload VARCHAR NOT NULL,
            parsed_payload VARCHAR,
            status VARCHAR NOT NULL DEFAULT 'PENDING',
            error_message VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_raw_import_records_batch ON raw_import_records(batch_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_raw_import_records_batch")
    op.execute("DROP TABLE IF EXISTS raw_import_records")
    op.execute("DROP SEQUENCE IF EXISTS raw_import_records_id_seq")
    op.execute("DROP INDEX IF EXISTS idx_import_batches_user")
    op.execute("DROP TABLE IF EXISTS import_batches")
    op.execute("DROP SEQUENCE IF EXISTS import_batches_id_seq")
    op.execute("DROP INDEX IF EXISTS idx_trade_reviews_trade_id")
    op.execute("DROP TABLE IF EXISTS trade_reviews")
    op.execute("DROP SEQUENCE IF EXISTS trade_reviews_id_seq")
