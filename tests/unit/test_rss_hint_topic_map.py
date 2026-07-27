"""C-3 子任务一 · hint↔topic 校准表护栏(确定性·非 LLM)。

四道:① 12 键闭集 = rss_track_sources.json industries(防赛道键漂移);
② 值 ⊆ 真实 topic 白名单(防瞎写 topic 名——校准的全部意义);
③ 结构 list + 无重复;④ 086 `_SECTOR_HINTS` 反转完整性(ACTIVE 20 的每个
topic→hint 对,反转后 yaml[hint] 必含 topic——防未来误删断供)。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"

# 迁移 086 `_SECTOR_HINTS` 逐字冻结(topic→hints·架构师人工对照·缺口④)。
# 不 import alembic versions(非包);漂移时本测炸 → 与 086 对照后有意更新。
_SECTOR_HINTS_086: dict[str, list[str]] = {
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

# C-0c PROPOSED 中台账第 3 轮终审逐字可证的 3 个(staging-verification-台账 C-0c 段);
# 其余 15 个待 Codex SELECT 佐证后按同法补——白名单闭集,补时须同步这里(带出处)。
_PROPOSED_LEDGER_VERIFIED = {"新能源车", "低空经济", "新能源"}

_TOPIC_WHITELIST = set(_SECTOR_HINTS_086) | _PROPOSED_LEDGER_VERIFIED


def _load_map() -> dict[str, list[str]]:
    return yaml.safe_load((_DATA_DIR / "rss_hint_topic_map.yaml").read_text(encoding="utf-8"))


def _industry_keys() -> set[str]:
    data = json.loads((_DATA_DIR / "rss_track_sources.json").read_text(encoding="utf-8"))
    return {item["key"] for item in data["industries"]}


def test_hint_keys_closed_set_matches_rss_sources():
    assert set(_load_map()) == _industry_keys() == {
        "ai", "semi", "robot", "auto", "energy", "bio",
        "space", "security", "tech", "consumer", "macro", "science",
    }


def test_values_are_lists_of_whitelisted_topics_no_dup():
    for hint, topics in _load_map().items():
        assert isinstance(topics, list), f"{hint} 值须是 list(1:N 校准结构)"
        assert len(topics) == len(set(topics)), f"{hint} 含重复 topic"
        unknown = set(topics) - _TOPIC_WHITELIST
        assert not unknown, f"{hint} 含白名单外 topic {unknown}(校准表不许瞎写名)"


def test_inversion_complete_against_086_sector_hints():
    mapping = _load_map()
    for topic, hints in _SECTOR_HINTS_086.items():
        for hint in hints:
            assert topic in mapping[hint], f"086 对照 {topic}→{hint} 反转丢失(断供)"


def test_honest_gaps_stay_empty_until_evidence():
    # security/science:086 seed 未挂任何 topic·PROPOSED 未证 → 空缺是校准结论;
    # 要填必须先过白名单测(即有 086/台账/Codex SELECT 出处),不许顺手塞。
    # tech 不在此列:架构师 C-3 扩(抽审裁定·非 086 反转),值仍 ⊆ 白名单。
    mapping = _load_map()
    for hint in ("security", "science"):
        assert mapping[hint] == [], f"{hint} 应为诚实空缺(填值须带出处并更新白名单)"
    assert mapping["tech"] == ["消费电子", "AI算力", "光模块"]  # 架构师 C-3 扩·逐字冻结
