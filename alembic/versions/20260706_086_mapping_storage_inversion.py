"""C-0a 存储反转 · a_share_mappings 加 generated_by/evidence_refs/status + 新表 mapping_topics + yaml 一次性迁入。

- 列:generated_by VARCHAR(40) / evidence_refs JSONB / status VARCHAR(20)
  (status 枚举应用层管:PROPOSED/ACTIVE/DEMOTED/ARCHIVED,列不建 DB enum·同 082 惯例)。
- 新表 mapping_topics:topic 级属性的家(结构洞)——description / global_drivers /
  sector_hints(hint→topic 对照·缺口④) / status / generated_by / updated_at。
- 数据迁入(读 data/ashare_mapping.yaml·此后 DB 即唯一真相、sync_mappings_to_db 已删):
  ① 成员行 INSERT ... ON CONFLICT (id) DO NOTHING——自然键 last-wins 合并同 C-2 ⑥;已存在行
    (含已验证行)不动;冷启动/漏 sync 环境也不断供(sync 删除后这是唯一 yaml→成员表通道);
  ② 存量全标 generated_by='MANUAL_LEGACY' + status='ACTIVE'(钉子①:正被 event_narrative /
    candidate_impacts 消费,标 PROPOSED 当场断供);
  ③ mapping_topics 每 topic 一行(description/global_drivers 原样[裁定③]·sector_hints 用
    MANUAL_LEGACY 人工对照·键 ⊆ rss_track_sources.json industries 12 键)。
- apply 归 Codex;**合并后应尽快 apply**——消费侧代码已改读 mapping_topics + status 列,
  未 apply 期间事件链会降级/报错(同「迁移一落 master Codex 即 apply」惯例)。

Revision ID: 20260706_086
Revises: 20260706_085
Create Date: 2026-07-06
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import sqlalchemy as sa
import yaml
from alembic import op


revision = "20260706_086"
down_revision = "20260706_085"
branch_labels = None
depends_on = None

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MAPPING_YAML = _REPO_ROOT / "data" / "ashare_mapping.yaml"

# hint→topic 人工对照 seed(缺口④·MANUAL_LEGACY):值 ⊆ rss_track_sources.json industries 12 键
# (ai/semi/robot/auto/energy/bio/space/security/tech/consumer/macro/science)。
# 人工判断的初版对照,C-0c 自动化生成后可改;未列出的 topic 落空列表。
_SECTOR_HINTS: dict[str, list[str]] = {
    "AI算力": ["ai", "semi"],
    "HBM": ["semi"],
    "光模块": ["semi", "ai"],
    "先进封装": ["semi"],
    "AI服务器": ["ai", "semi"],
    "PCB": ["semi"],
    "液冷": ["ai"],
    "半导体设备": ["semi"],
    "消费电子": ["consumer"],
    "机器人": ["robot"],
    "固态电池": ["energy", "auto"],
    "锂电材料": ["energy", "auto"],
    "铜": ["energy", "macro"],
    "铝": ["energy", "macro"],
    "稀土": ["auto", "robot", "macro"],
    "油气": ["energy", "macro"],
    "航运": ["macro"],
    "创新药": ["bio"],
    "CXO": ["bio"],
    "军工": ["space", "macro"],
}
_VALID_HINT_KEYS = {
    "ai", "semi", "robot", "auto", "energy", "bio",
    "space", "security", "tech", "consumer", "macro", "science",
}


def _load_yaml() -> dict[str, Any]:
    if not _MAPPING_YAML.exists():
        raise FileNotFoundError(
            f"{_MAPPING_YAML} 不存在——C-0a 迁入需要存量 yaml(迁入后 DB 才是唯一真相),不可静默跳过"
        )
    data = yaml.safe_load(_MAPPING_YAML.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def _member_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    """yaml 成员行 → 自然键行(id=topic:node:ts_code·重复 last-wins,同 C-2 ⑥ 合并语义)。"""
    by_key: dict[str, dict[str, Any]] = {}
    for topic, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        updated_at = cfg.get("updated_at")
        for node, items in (cfg.get("nodes") or {}).items():
            for item in items or []:
                ts_code = item.get("ts_code")
                if not ts_code:
                    continue
                natural_id = f"{topic}:{node}:{ts_code}"
                by_key[natural_id] = {
                    "id": natural_id,
                    "topic": topic,
                    "industry_chain_node": node,
                    "ts_code": ts_code,
                    "stock_name": item.get("name"),
                    "relation_type": item.get("relation_type"),
                    "relation_strength": float(item.get("relation_strength") or 0.5),
                    "evidence": item.get("evidence"),
                    "evidence_source": item.get("evidence_source"),
                    "updated_at": updated_at,
                }
    return list(by_key.values())


def _topic_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for topic, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        hints = _SECTOR_HINTS.get(topic, [])
        unknown = set(hints) - _VALID_HINT_KEYS
        if unknown:
            raise ValueError(f"sector_hints 对照含非法赛道键 {unknown}(须 ⊆ rss_track_sources.json 12 键)")
        rows.append(
            {
                "topic": topic,
                "description": str(cfg.get("description") or ""),
                "global_drivers": json.dumps([str(x) for x in (cfg.get("global_drivers") or [])], ensure_ascii=False),
                "sector_hints": json.dumps(hints, ensure_ascii=False),
                "updated_at": cfg.get("updated_at"),
            }
        )
    return rows


def upgrade() -> None:
    op.execute("ALTER TABLE a_share_mappings ADD COLUMN IF NOT EXISTS generated_by VARCHAR(40)")
    op.execute("ALTER TABLE a_share_mappings ADD COLUMN IF NOT EXISTS evidence_refs JSONB")
    op.execute("ALTER TABLE a_share_mappings ADD COLUMN IF NOT EXISTS status VARCHAR(20)")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS mapping_topics (
            topic          VARCHAR PRIMARY KEY,
            description    TEXT,
            global_drivers JSONB NOT NULL DEFAULT '[]'::jsonb,
            sector_hints   JSONB NOT NULL DEFAULT '[]'::jsonb,
            status         VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
            generated_by   VARCHAR(40),
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )

    data = _load_yaml()
    conn = op.get_bind()
    members = _member_rows(data)
    if members:
        conn.execute(
            sa.text(
                """
                INSERT INTO a_share_mappings (
                    id, topic, industry_chain_node, ts_code, stock_name,
                    relation_type, relation_strength, evidence, evidence_source,
                    generated_by, status, updated_at
                )
                VALUES (
                    :id, :topic, :industry_chain_node, :ts_code, :stock_name,
                    :relation_type, :relation_strength, :evidence, :evidence_source,
                    'MANUAL_LEGACY', 'ACTIVE',
                    COALESCE(CAST(:updated_at AS timestamptz), now())
                )
                ON CONFLICT (id) DO NOTHING
                """
            ),
            members,
        )
    # 钉子①:存量(含 sync 时代已有行)全标 MANUAL_LEGACY + ACTIVE,不断供
    conn.execute(
        sa.text(
            """
            UPDATE a_share_mappings
            SET generated_by = COALESCE(generated_by, 'MANUAL_LEGACY'),
                status = COALESCE(status, 'ACTIVE')
            """
        )
    )
    topics = _topic_rows(data)
    if topics:
        conn.execute(
            sa.text(
                """
                INSERT INTO mapping_topics (
                    topic, description, global_drivers, sector_hints,
                    status, generated_by, updated_at
                )
                VALUES (
                    :topic, :description, CAST(:global_drivers AS jsonb), CAST(:sector_hints AS jsonb),
                    'ACTIVE', 'MANUAL_LEGACY',
                    COALESCE(CAST(:updated_at AS timestamptz), now())
                )
                ON CONFLICT (topic) DO NOTHING
                """
            ),
            topics,
        )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS mapping_topics")
    op.execute("ALTER TABLE a_share_mappings DROP COLUMN IF EXISTS status")
    op.execute("ALTER TABLE a_share_mappings DROP COLUMN IF EXISTS evidence_refs")
    op.execute("ALTER TABLE a_share_mappings DROP COLUMN IF EXISTS generated_by")
