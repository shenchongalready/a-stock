"""stock_metadata 加 org_id 列(ORGID-PERSIST·2026-07-15)。

巨潮 orgId 持久化(台账「orgId 批量源探针」段·Codex-DB real-env 证据):
- nullable **无 UNIQUE**——全历史 259 个共享 orgId(换股/继承),当前无重也不假定永久唯一;
- orgId=不透明标识(430047 公告响应已返新代码 920047 实证·证券代码恒以本地 canonical ts_code 为准);
- 回填走批量表 szse_stock.json(统一表 rows≈6213·覆盖 5540/5540 含 BJ),apply+backfill 归 Codex-DB;
- 显式 ANALYZE stock_metadata(spec 钉·回填前后统计新鲜)。

downgrade:丢 org_id 列数据——可再生(批量源单次拉表即重建·非不可恢复损失),仍属有损降级。
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260715_100"
down_revision = "20260714_099"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("stock_metadata", sa.Column("org_id", sa.String(), nullable=True))
    op.execute("ANALYZE stock_metadata")


def downgrade() -> None:
    # 有损:org_id 数据随列删除(可经批量源重建)
    op.drop_column("stock_metadata", "org_id")
