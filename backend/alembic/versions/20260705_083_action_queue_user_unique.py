"""B-3 action_queue 唯一键换 (user_id, source_type, source_id) —— EVENT_HIT per-user 扇出前提。

裁定偏差登记(spec §三 B-3):原「表结构不动」→ 改唯一键含 user_id → 因 EVENT_HIT 一事件扇出多用户
会被 047 全局 (source_type, source_id) 唯一吞(第二用户 DO NOTHING)→ 影响面 ALERT 零改
(alert_triggers.id 本全局唯一、加 user_id 是超集不改行为)。
只换索引·非加列:user_id 列 039 已建 + 062 NOT NULL + 063 RLS,无回填/无补 RLS。
真库 gate(Codex):apply 往返 + 索引换后 RLS 仍生效 + user_id 无 NULL。

Revision ID: 20260705_083
Revises: 20260705_082
Create Date: 2026-07-05
"""

from __future__ import annotations

from alembic import op


revision = "20260705_083"
down_revision = "20260705_082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_action_queue_source")
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_action_queue_user_source
        ON action_queue(user_id, source_type, source_id)
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_action_queue_user_source")
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_action_queue_source
        ON action_queue(source_type, source_id)
        """
    )
