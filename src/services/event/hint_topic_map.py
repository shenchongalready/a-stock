"""C-3 子任务二 · RSS 赛道 hint → mapping topic 校准表加载(hint 消费唯一入口)。

数据源 `data/rss_hint_topic_map.yaml`(子任务一校准·1:N·护栏测 test_rss_hint_topic_map);
消费纪律:hint 补召回只对 **ACTIVE** topic 生效(PROPOSED 走影子链、不经 hint 进链),
交集在 `hint_topics_for` 里做——caller 传 ACTIVE 快照的 topic 集。
静态文件、进程内缓存;测试用 `load_hint_topic_map.cache_clear()`。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

_MAP_PATH = Path(__file__).resolve().parents[3] / "data" / "rss_hint_topic_map.yaml"


@lru_cache(maxsize=1)
def load_hint_topic_map() -> dict[str, tuple[str, ...]]:
    data = yaml.safe_load(_MAP_PATH.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("rss_hint_topic_map.yaml 顶层须是 dict(hint key → topic 列表)")
    return {
        str(hint): tuple(str(topic) for topic in (topics or []))
        for hint, topics in data.items()
    }


def hint_topics_for(sector_hint: str | None, active_topics: set[str]) -> list[str]:
    """校准表值 ∩ ACTIVE topic 集(保校准表序)。未知 hint / 空 hint → []。"""
    if not sector_hint:
        return []
    mapped = load_hint_topic_map().get(str(sector_hint), ())
    return [topic for topic in mapped if topic in active_topics]
