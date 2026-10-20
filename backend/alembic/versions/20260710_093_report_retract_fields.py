"""RETRACTED 报告留痕两列(B1 传播报告处置·留痕方案裁案 1·2026-07-10)。

- reports + report_documents 两表加 retracted_at TIMESTAMP + retracted_reason VARCHAR,
  均 nullable(非 RETRACTED 行恒 NULL·语义中性缺失);tombstone 详情读此二列点亮退役时间/原因。
- 列级 ADD COLUMN IF NOT EXISTS·apply 归 Codex。

Revision ID: 20260710_093
Revises: 20260709_092
Create Date: 2026-07-10
"""

from __future__ import annotations

from alembic import op


revision = "20260710_093"
down_revision = "20260709_092"
branch_labels = None
depends_on = None

_TABLES = ("reports", "report_documents")


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS retracted_at TIMESTAMP")
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS retracted_reason VARCHAR")


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS retracted_reason")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS retracted_at")
