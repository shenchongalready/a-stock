"""C-4 子一 Amend:theme_auto_processed_clusters 处理台账(去重单一真相)。

- 每个过门簇处理后**无论 outcome**(proposed/llm_skipped/noise_name/shape_invalid/
  no_evidence/slug_conflict)都入账——上一版只有 proposed 簇落 themes 行,
  弃权/拒名簇下轮重烧 LLM;ledger 记全处理态治此。
- 去重主门改查本表(themes.evidence.cluster_key 留作溯源);degrade 类(parse 失败/
  LLM error/budget 停/护栏截断)**不入账** = 下轮重试(同 C-0c 批留 unassigned 哲学)。
- 建表级·apply 归 Codex。

Revision ID: 20260708_091
Revises: 20260708_090
Create Date: 2026-07-08
"""

from __future__ import annotations

from alembic import op


revision = "20260708_091"
down_revision = "20260708_090"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS theme_auto_processed_clusters (
            cluster_key VARCHAR PRIMARY KEY,
            outcome VARCHAR NOT NULL,
            processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS theme_auto_processed_clusters")
