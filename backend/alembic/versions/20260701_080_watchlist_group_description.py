"""㉓ watchlist_groups 加 description TEXT NULL —— 分组描述(create/update 接受、列表/详情返回)。

Revision ID: 20260701_080
Revises: 20260701_079
Create Date: 2026-07-01
"""

from __future__ import annotations

from alembic import op


revision = "20260701_080"
down_revision = "20260701_079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE watchlist_groups ADD COLUMN IF NOT EXISTS description TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE watchlist_groups DROP COLUMN IF EXISTS description")
