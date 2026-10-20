"""trade_reviews 先迁后 drop·第二步(drop·独立支):删 legacy 表 + 序列。

- 前置(裁定 637720d):097 已把 12 行迁入 account_trade_reviews 且 Codex 对账 12/12 逐位
  一致后才 apply 本迁移——两迁移分步 apply,对账夹中间。
- DROP TABLE 级联删其上索引(idx_trade_reviews_trade_id)与 RLS 政策(迁移 063)、grant
  (迁移 064/067 授予 tenant 角色的随表消亡);序列非 OWNED BY,需显式 drop。
- downgrade:表+序列+索引按原 DDL(迁移 040 逐字)重建;数据不回(canonical 数据在
  account_trade_reviews,如需回填走 097 downgrade 前的 legacy_review_id 反向导出);
  RLS/grant(063/064/067)不随此重建,如需按清单重放。

Revision ID: 20260711_098
Revises: 20260711_097
Create Date: 2026-07-11
"""

from __future__ import annotations

from alembic import op


revision = "20260711_098"
down_revision = "20260711_097"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS trade_reviews")
    op.execute("DROP SEQUENCE IF EXISTS trade_reviews_id_seq")


def downgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS trade_reviews_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS trade_reviews (
            id BIGINT PRIMARY KEY DEFAULT nextval('trade_reviews_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            trade_id BIGINT NOT NULL,
            ts_code VARCHAR NOT NULL,
            review_date DATE NOT NULL DEFAULT CURRENT_DATE,
            mistake_tags VARCHAR,
            lesson VARCHAR,
            next_action VARCHAR,
            score INTEGER,
            llm_summary VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_trade_reviews_trade_id ON trade_reviews(trade_id)")
