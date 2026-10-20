"""event_stock_impacts 存量 dedup + uq(event_id, ts_code)(P-10·which-wins 已裁·2026-07-10)。

- P-10 摸底:重复 (event_id, ts_code) 111 组/225 行——非真冲突·同轮重插 bug;业务 payload
  无差异,唯一差异 = market_validation.validated_at(验证审计时间戳)。
- which-wins 裁定:每组保留 `market_validation->>'validated_at' DESC NULLS LAST,
  updated_at DESC, id DESC` 首行(留最新验证审计),删其余;validated_at 为 ISO 文本,
  字典序 = 时间序。随后加 uq 防再生(写口 ON CONFLICT DO NOTHING 同车)。
- apply 归 Codex;验收 = 重复组归 0 + 双插 23505。downgrade 只撤约束(删行不可逆)。

Revision ID: 20260710_095
Revises: 20260710_094
Create Date: 2026-07-10
"""

from __future__ import annotations

from alembic import op


revision = "20260710_095"
down_revision = "20260710_094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DELETE FROM event_stock_impacts esi
        USING (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY event_id, ts_code
                       ORDER BY (market_validation->>'validated_at') DESC NULLS LAST,
                                updated_at DESC,
                                id DESC
                   ) AS rn
            FROM event_stock_impacts
        ) ranked
        WHERE esi.id = ranked.id
          AND ranked.rn > 1
        """
    )
    op.execute(
        "ALTER TABLE event_stock_impacts "
        "ADD CONSTRAINT uq_event_stock_impacts_event_ts UNIQUE (event_id, ts_code)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE event_stock_impacts DROP CONSTRAINT IF EXISTS uq_event_stock_impacts_event_ts"
    )
