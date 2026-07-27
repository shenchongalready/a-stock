"""trade_reviews 先迁后 drop·第一步(迁数据):12 行 legacy 复盘迁入 canonical account_trade_reviews。

- 探针+裁定(2026-07-11,commit 637720d):trade_reviews 12 行全未迁、src 读写引用零
  (canonical 写口 DM-4 P1-① 起已改写 account_trade_reviews);拆两迁移、对账夹中间——
  Codex apply 097 → 12/12 逐位对账一致 → 才 apply 098 drop。
- 幂等:legacy_review_id 承接原表 id,靠偏唯一索引 uq_account_trade_reviews_legacy
  (迁移 005 建,WHERE legacy_review_id IS NOT NULL)做 ON CONFLICT 索引推断,重跑 DO NOTHING。
- 时区显式(裁定★):原表 created_at/updated_at 为 naive TIMESTAMP(墙钟语义=上海),目标列
  timestamptz,用 AT TIME ZONE 'Asia/Shanghai' 显式钉语义,避免依赖会话时区隐式转造成漂移;
  review_date 为 DATE,原样。
- account_id=1(裁定:单账户系统,legacy 行全归主账户);原表 family_id 目标表无对应列,弃。
- downgrade(回炉修 2026-07-11,Codex 中间闸证伪):canonical 迁移前已有 2 行 preexisting
  带 legacy_review_id(1,2·不与现 trade_reviews.id 重合)——原「IS NOT NULL」口径会误删它们。
  改为只删 legacy_review_id 落在当前 trade_reviews.id 集合内的行=恰好本次迁入的 12 行。
  「不误删 preexisting」是硬约束;数据迁移 downgrade 为 best-effort——若从 098 之后整链
  downgrade,098 先重建空 trade_reviews → 子查询空集 → 本 downgrade 空操作,12 行留存
  canonical(可接受,canonical 即真相)。

Revision ID: 20260711_097
Revises: 20260710_096
Create Date: 2026-07-11
"""

from __future__ import annotations

from alembic import op


revision = "20260711_097"
down_revision = "20260710_096"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO account_trade_reviews (
            legacy_review_id, account_id, user_id, trade_id, ts_code, review_date,
            mistake_tags, lesson, next_action, score, llm_summary, created_at, updated_at
        )
        SELECT
            id, 1, user_id, trade_id, ts_code, review_date,
            mistake_tags, lesson, next_action, score, llm_summary,
            created_at AT TIME ZONE 'Asia/Shanghai',
            updated_at AT TIME ZONE 'Asia/Shanghai'
        FROM trade_reviews
        ON CONFLICT (legacy_review_id) WHERE legacy_review_id IS NOT NULL DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM account_trade_reviews
        WHERE legacy_review_id IN (SELECT id FROM trade_reviews)
        """
    )
