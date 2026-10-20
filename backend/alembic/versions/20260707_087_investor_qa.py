"""C-1a 互动易问答独立表 investor_qa(硬塞 news_articles 会污染新闻管线去重/情绪/新鲜度·spec ⑤)。

- 来源:巨潮 irm.cninfo.com.cn 两步 API(C-1d 移植·本迁移只建表);pubDate 毫秒 → pub_date TIMESTAMPTZ。
- main_content=投资者提问(**零效力**·散户提问是题材造谣温床·仅留上下文);
  attached_content=公司回复(**效力载体**·非空才算证据·档位 0.8);attached_author=回复方。
- **幂等键 UNIQUE (ts_code, pub_date, content_hash)**——参考仓无稳定 qa id;C-1d 实现若发现稳定 id
  则改用(spec 留门)。content_hash=提问+回复内容哈希。
- 增量拉取按 (ts_code, pub_date) 索引锚 startDay(⑥ 复刻 C-0b TTL 断点)。
- apply 归 Codex(建表级·无数据迁入)。

Revision ID: 20260707_087
Revises: 20260706_086
Create Date: 2026-07-07
"""

from __future__ import annotations

from alembic import op


revision = "20260707_087"
down_revision = "20260706_086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS investor_qa (
            id               BIGSERIAL PRIMARY KEY,
            ts_code          VARCHAR(16) NOT NULL,
            org_id           VARCHAR(40),
            pub_date         TIMESTAMPTZ NOT NULL,
            main_content     TEXT,
            attached_content TEXT,
            attached_author  VARCHAR(120),
            content_hash     VARCHAR(64) NOT NULL,
            source           VARCHAR(40) NOT NULL DEFAULT 'cninfo_irm',
            raw              JSONB,
            created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_investor_qa_natural UNIQUE (ts_code, pub_date, content_hash)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_investor_qa_ts_pub ON investor_qa (ts_code, pub_date DESC)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_investor_qa_ts_pub")
    op.execute("DROP TABLE IF EXISTS investor_qa")
