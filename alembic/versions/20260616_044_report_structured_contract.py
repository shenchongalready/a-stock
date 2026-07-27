"""Structured stock report contract fields."""

from __future__ import annotations

from alembic import op


revision = "20260616_044"
down_revision = "20260616_043"
branch_labels = None
depends_on = None


STRUCTURED_COLUMNS = (
    "subject_ts_code VARCHAR(24)",
    "sections JSON",
    "citations JSON",
    "confidence DECIMAL(20,8)",
    "model VARCHAR",
    "audit_id VARCHAR",
    "external_audit_id VARCHAR",
    "missing_sections JSON",
)


def upgrade() -> None:
    for table in ("reports", "report_documents"):
        for column in STRUCTURED_COLUMNS:
            op.execute(f"ALTER TABLE IF EXISTS {table} ADD COLUMN IF NOT EXISTS {column}")
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_report_documents_user_subject
        ON report_documents(user_id, report_type, subject_ts_code, generated_at DESC)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_report_documents_user_subject")
    for table in ("report_documents", "reports"):
        for column in reversed(STRUCTURED_COLUMNS):
            op.execute(f"ALTER TABLE IF EXISTS {table} DROP COLUMN IF EXISTS {column.split()[0]}")
