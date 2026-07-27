"""O-C RAWCAP(观测性维·2026-07-14):承重 LLM 原文取证表 llm_raw_captures。

- 捕获点=llm_service.chat OK 路(咽喉后·承重白名单默认开·env 总闸留彻底关出口);
  写入经 Dramatiq actor 异步(热路径零同步写)。
- llm_call_id = 软 FK llm_calls.id(钉②·无外键约束——llm_calls 高频写不背约束开销,
  actor 异步落库时主行必已存在,孤儿容忍度=取证面可接受)。
- 90 天滚动保留(日 job 删 captured_at 过期·retention 天数 env 可调)。
- 只建表;apply 归 Codex。

Revision ID: 20260714_099
Revises: 20260711_098
Create Date: 2026-07-14
"""

from __future__ import annotations

from alembic import op


revision = "20260714_099"
down_revision = "20260711_098"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS llm_raw_captures_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS llm_raw_captures (
            id BIGINT PRIMARY KEY DEFAULT nextval('llm_raw_captures_id_seq'),
            llm_call_id BIGINT,
            task_type VARCHAR NOT NULL,
            model VARCHAR,
            feature VARCHAR,
            user_id BIGINT,
            prompt_hash VARCHAR NOT NULL,
            response_hash VARCHAR,
            raw_request JSONB NOT NULL,
            raw_response TEXT,
            captured_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_llm_raw_captures_captured_at ON llm_raw_captures(captured_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_llm_raw_captures_llm_call ON llm_raw_captures(llm_call_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_llm_raw_captures_prompt_hash ON llm_raw_captures(prompt_hash)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_llm_raw_captures_prompt_hash")
    op.execute("DROP INDEX IF EXISTS idx_llm_raw_captures_llm_call")
    op.execute("DROP INDEX IF EXISTS idx_llm_raw_captures_captured_at")
    op.execute("DROP TABLE IF EXISTS llm_raw_captures")
    op.execute("DROP SEQUENCE IF EXISTS llm_raw_captures_id_seq")
