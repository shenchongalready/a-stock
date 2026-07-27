"""A-4(D-4/AO-2) news_articles 加 sector_hint —— RSS 赛道 hint 随文入库(单值·多值走 news_theme_tags)。

加 NULL 列=元数据级低锁;真库 apply 归 Codex(news_articles 量·验锁/耗时)。

Revision ID: 20260706_084
Revises: 20260705_083
Create Date: 2026-07-06
"""

from __future__ import annotations

from alembic import op


revision = "20260706_084"
down_revision = "20260705_083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE news_articles ADD COLUMN IF NOT EXISTS sector_hint VARCHAR")


def downgrade() -> None:
    op.execute("ALTER TABLE news_articles DROP COLUMN IF EXISTS sector_hint")
