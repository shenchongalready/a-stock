"""C-2 a_share_mappings 加 validation_stats JSONB + last_validated_at —— 事件研究验证留痕。

validation_stats per horizon 形状定死(拍定⑤):{n, mean_ret, t, consistency, verdict,
benchmark:'csi300'|'abs'};verdict ∈ validated/not_significant/insufficient/window_not_matured;
顶层另有 verdict_overall(DEMOTED 意图在此承载·status 枚举列归 C-0 存储反转·不抢)。
apply 归 Codex(小表·加 NULL 列元数据级)。

Revision ID: 20260706_085
Revises: 20260706_084
Create Date: 2026-07-06
"""

from __future__ import annotations

from alembic import op


revision = "20260706_085"
down_revision = "20260706_084"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE a_share_mappings ADD COLUMN IF NOT EXISTS validation_stats JSONB")
    op.execute("ALTER TABLE a_share_mappings ADD COLUMN IF NOT EXISTS last_validated_at TIMESTAMPTZ")


def downgrade() -> None:
    op.execute("ALTER TABLE a_share_mappings DROP COLUMN IF EXISTS last_validated_at")
    op.execute("ALTER TABLE a_share_mappings DROP COLUMN IF EXISTS validation_stats")
