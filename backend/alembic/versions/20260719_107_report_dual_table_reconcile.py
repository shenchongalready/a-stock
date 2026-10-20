"""Reconcile linked user report documents with their report ledger rows.

Revision ID: 20260719_107
Revises: 20260719_106
Create Date: 2026-07-19

The upgrade first normalizes invalid legacy links by detaching only the nullable
``legacy_report_id`` pointer (plus ``updated_at``), preserving each document as
the authoritative user-owned record.  It then asserts link integrity, creates
missing user-facing projections for valid owned reports, and treats existing
valid documents as authoritative for mutable status and retraction fields.
System reports and native pure documents are never projected or rewritten.

★ forward normalization IRREVERSIBLE: detached invalid pointers cannot be
reconstructed safely because there is no trustworthy report identity to restore.
The migration never guesses a replacement by title, timestamp, or production id.

★ downgrade LOSSY/IRREVERSIBLE: a reconciliation cannot distinguish documents
created by this migration from legitimate documents created concurrently, and
the pre-reconciliation status drift cannot be reconstructed.  Explicit operator
confirmation is required; the confirmed downgrade intentionally leaves repaired
data intact instead of deleting documents or recreating drift.
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op


revision: str = "20260719_107"
down_revision: str | None = "20260719_106"
branch_labels: str | None = None
depends_on: str | None = None


_NORMALIZE_INVALID_LINKS_SQL = """
UPDATE report_documents AS d
SET legacy_report_id = NULL,
    updated_at = now()
WHERE d.legacy_report_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM reports AS r
      WHERE r.id = d.legacy_report_id
        AND r.user_id IS NOT NULL
        AND r.user_id = d.user_id
  )
"""

_ASSERT_LINK_INTEGRITY_SQL = """
SELECT d.id
FROM report_documents AS d
LEFT JOIN reports AS r
  ON r.id = d.legacy_report_id
 AND r.user_id = d.user_id
 AND r.user_id IS NOT NULL
WHERE d.legacy_report_id IS NOT NULL
  AND r.id IS NULL
ORDER BY d.id
LIMIT 1
"""

_BACKFILL_MISSING_DOCUMENTS_SQL = """
INSERT INTO report_documents (
    legacy_report_id,
    user_id,
    account_id,
    report_type,
    title,
    content_markdown,
    object_path,
    status,
    generated_at,
    subject_ts_code,
    sections,
    citations,
    confidence,
    model,
    audit_id,
    external_audit_id,
    missing_sections,
    retracted_at,
    retracted_reason
)
SELECT
    r.id,
    r.user_id,
    (
        SELECT ia.id
        FROM investment_accounts AS ia
        WHERE ia.user_id = r.user_id
          AND (
              ia.id = r.account_id
              OR ia.legacy_account_id = r.account_id
          )
        ORDER BY CASE WHEN ia.id = r.account_id THEN 0 ELSE 1 END, ia.id
        LIMIT 1
    ),
    r.report_type,
    r.title,
    r.content_markdown,
    r.file_path,
    r.status,
    r.generated_at,
    r.subject_ts_code,
    r.sections,
    r.citations,
    r.confidence,
    r.model,
    r.audit_id,
    r.external_audit_id,
    r.missing_sections,
    r.retracted_at,
    r.retracted_reason
FROM reports AS r
JOIN app_users AS u
  ON u.id = r.user_id
WHERE r.user_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1
      FROM report_documents AS existing_document
      WHERE existing_document.legacy_report_id = r.id
        AND existing_document.user_id = r.user_id
  )
ON CONFLICT (legacy_report_id) WHERE legacy_report_id IS NOT NULL
DO NOTHING
"""

_ALIGN_LINKED_STATUS_SQL = """
UPDATE reports AS r
SET status = d.status,
    retracted_at = d.retracted_at,
    retracted_reason = d.retracted_reason,
    updated_at = now()
FROM report_documents AS d
WHERE d.legacy_report_id = r.id
  AND d.user_id = r.user_id
  AND r.user_id IS NOT NULL
  AND (
      r.status,
      r.retracted_at,
      r.retracted_reason
  ) IS DISTINCT FROM (
      d.status,
      d.retracted_at,
      d.retracted_reason
  )
"""


def _assert_link_integrity() -> None:
    """Fail loudly if normalization left any dangling, cross-owner, or system link."""
    invalid_link = (
        op.get_bind()
        .execute(sa.text(_ASSERT_LINK_INTEGRITY_SQL))
        .first()
    )
    if invalid_link is not None:
        raise RuntimeError(
            "20260719_107 report link integrity assertion failed after normalization: "
            f"document_id={invalid_link[0]}"
        )


def upgrade() -> None:
    op.execute(_NORMALIZE_INVALID_LINKS_SQL)
    _assert_link_integrity()
    op.execute(_BACKFILL_MISSING_DOCUMENTS_SQL)
    op.execute(_ALIGN_LINKED_STATUS_SQL)
    op.execute("ANALYZE reports")
    op.execute("ANALYZE report_documents")


def downgrade() -> None:
    """LOSSY/IRREVERSIBLE: repaired document identity and prior drift cannot be reconstructed."""
    if os.environ.get("ALLOW_LOSSY_DOWNGRADE_107") != "1":
        raise RuntimeError(
            "20260719_107 downgrade is LOSSY/IRREVERSIBLE: reconciled documents cannot be "
            "distinguished safely and prior report status drift cannot be reconstructed. "
            "Set ALLOW_LOSSY_DOWNGRADE_107=1 to acknowledge the no-op data downgrade."
        )
    # Deliberate no-op: deleting repaired documents or restoring drift would be
    # less safe than retaining the forward-reconciled data.
