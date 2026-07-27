"""watchlist uq 重建 NULLS NOT DISTINCT(修复车A BZ-4·P-1 探针坐实·2026-07-10 裁定)。

- P-1 实证:`uq_watchlist_owner_code` 为 PG 默认 NULLS DISTINCT,主路径 account_id IS NULL 下
  唯一约束空转(事务内双插同 (user_id, NULL, ts_code) ACTIVE 行无 23505)→「归档释放 uq」DB 兜底失效。
- 裁定:PG16 原生 NULLS NOT DISTINCT 重建(P-2 零重复存量·直接迁不必先清);偏唯一谓词
  status = 'ACTIVE' 原样保留;迁后 POSITION_SYNC 建行 / batch 入池 ON CONFLICT DO NOTHING 真生效。
- apply 归 Codex;验收=复跑 P-1 双插探针应转 23505。

Revision ID: 20260710_094
Revises: 20260710_093
Create Date: 2026-07-10
"""

from __future__ import annotations

from alembic import op


revision = "20260710_094"
down_revision = "20260710_093"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_watchlist_owner_code")
    op.execute(
        "CREATE UNIQUE INDEX uq_watchlist_owner_code "
        "ON watchlist (user_id, account_id, ts_code) NULLS NOT DISTINCT "
        "WHERE status = 'ACTIVE'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_watchlist_owner_code")
    op.execute(
        "CREATE UNIQUE INDEX uq_watchlist_owner_code "
        "ON watchlist (user_id, account_id, ts_code) "
        "WHERE status = 'ACTIVE'"
    )
