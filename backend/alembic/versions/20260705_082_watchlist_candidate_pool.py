"""B-1 watchlist 扩展为生命周期候选池(方案甲·裁定 D-1) —— stage/source_ref_id/stage_changed_at。

- stage: CANDIDATE/VERIFYING/VERIFIED/DECIDED/HOLDING/ARCHIVED(应用层枚举,列 VARCHAR 不建 DB enum);
  存量行经 server_default 自动回填 'CANDIDATE'(D-1:曾研判过的可选回填 VERIFIED,v1 不强求)。
- source_ref_id: 承载异构引用(SCREENER 查询快照 id / EVENT event_id / THEME theme_id),NULL=人工。
- source 列(023:VARCHAR(80) 非 enum)不 ALTER,仅 doc 记新增允许值 SCREENER/EVENT/THEME/TARGETED。
- uq_watchlist_owner_code(status='ACTIVE' 偏唯一)不动;归档口径=stage→ARCHIVED 必须同时 status 置非
  'ACTIVE'(释放偏唯一键、允许同股重新入池),纪律见 BACKEND_TECHNICAL.md。

Revision ID: 20260705_082
Revises: 20260701_081
Create Date: 2026-07-05
"""

from __future__ import annotations

from alembic import op


revision = "20260705_082"
down_revision = "20260701_081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE watchlist ADD COLUMN IF NOT EXISTS stage VARCHAR(40) NOT NULL DEFAULT 'CANDIDATE'")
    op.execute("ALTER TABLE watchlist ADD COLUMN IF NOT EXISTS source_ref_id VARCHAR(120)")
    op.execute("ALTER TABLE watchlist ADD COLUMN IF NOT EXISTS stage_changed_at TIMESTAMPTZ NOT NULL DEFAULT now()")


def downgrade() -> None:
    op.execute("ALTER TABLE watchlist DROP COLUMN IF EXISTS stage_changed_at")
    op.execute("ALTER TABLE watchlist DROP COLUMN IF EXISTS source_ref_id")
    op.execute("ALTER TABLE watchlist DROP COLUMN IF EXISTS stage")
