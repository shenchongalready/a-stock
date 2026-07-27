"""C-1d investor_qa 补 confirm 工作流两列(confirm_status + llm_verdicts·对齐 ir_record 088 结构)。

- confirm_status:PENDING(待 LLM 确认·含存量·server_default 回填)/CONFIRMED/REJECTED/SKIPPED;
  幂等 B 案配套:公司答复到达时 fetch 侧 DO UPDATE 置回 'PENDING' 重新确认。
- llm_verdicts JSONB:{mapping_id: {confirmed, snippet}} 判定缓存(防重复 LLM 花费)。
- 加列级·apply 归 Codex。

Revision ID: 20260708_089
Revises: 20260708_088
Create Date: 2026-07-08
"""

from __future__ import annotations

from alembic import op


revision = "20260708_089"
down_revision = "20260708_088"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE investor_qa ADD COLUMN IF NOT EXISTS confirm_status VARCHAR(20) NOT NULL DEFAULT 'PENDING'")
    op.execute("ALTER TABLE investor_qa ADD COLUMN IF NOT EXISTS llm_verdicts JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE investor_qa DROP COLUMN IF EXISTS llm_verdicts")
    op.execute("ALTER TABLE investor_qa DROP COLUMN IF EXISTS confirm_status")
