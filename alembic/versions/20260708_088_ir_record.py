"""C-1c-ii 渠道 B:投资者关系活动记录表 ir_record(巨潮 hisAnnouncement·深+北 0.8 骨干)。

- 幂等键(裁定 A 案):UNIQUE (announcement_id) NOT NULL——cninfo announcementId 语义稳定
  (fetch 现成取用);缺 id 的行 fetch 侧诚实丢弃不入库(DE-FAB)。
- confirm_status:PENDING(待 LLM 确认)/CONFIRMED(≥1 mapping 确认并挂 0.8)/REJECTED(全拒)/
  SKIPPED(无候选 mapping / PDF 抽取失败·原因入 llm_verdicts._reason)。
- llm_verdicts JSONB:{mapping_id: {confirmed, snippet}} 判定缓存(防重复 LLM 花费·预算护栏配套)。
- (ts_code, ann_date DESC) 索引:增量周窗拉取 + 按票回查。
- 覆盖声明:SZSE+BJ(沪市 v1 诚实空缺·探针证伪巨潮沪市渠道·已裁)。
- apply 归 Codex(建表级·无数据迁入)。

Revision ID: 20260708_088
Revises: 20260707_087
Create Date: 2026-07-08
"""

from __future__ import annotations

from alembic import op


revision = "20260708_088"
down_revision = "20260707_087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS ir_record (
            id              BIGSERIAL PRIMARY KEY,
            ts_code         VARCHAR(16) NOT NULL,
            sec_code        VARCHAR(10),
            org_id          VARCHAR(40),
            title           TEXT NOT NULL,
            announcement_id VARCHAR(160) NOT NULL,
            ann_date        TIMESTAMPTZ NOT NULL,
            adjunct_url     TEXT,
            confirm_status  VARCHAR(20) NOT NULL DEFAULT 'PENDING',
            llm_verdicts    JSONB,
            raw             JSONB,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_ir_record_announcement UNIQUE (announcement_id)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_ir_record_ts_ann ON ir_record (ts_code, ann_date DESC)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_ir_record_ts_ann")
    op.execute("DROP TABLE IF EXISTS ir_record")
