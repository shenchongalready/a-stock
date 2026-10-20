"""C-4 主题自动生成:themes 补 evidence JSONB 列(仅 kind='AUTO' 提议行用·SYSTEM/USER 行零成本)。

- evidence:{news_ids, concepts, entities, proposed_at, cluster_size}——LLM 提议的确定性依据,
  无据不入库;**收养(AUTO→SYSTEM)后留痕不清**(人工决策依据·清了不可溯)。
- slug 唯一约束已在 041 建表(UNIQUE(slug))——四态硬去重的 DB 层依托,本迁移不重复加。
- 加列级·apply 归 Codex。

Revision ID: 20260708_090
Revises: 20260708_089
Create Date: 2026-07-08
"""

from __future__ import annotations

from alembic import op


revision = "20260708_090"
down_revision = "20260708_089"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE themes ADD COLUMN IF NOT EXISTS evidence JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE themes DROP COLUMN IF EXISTS evidence")
