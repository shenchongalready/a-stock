"""INDEX-KLINE-COUNT-CAP · 腾讯 fqkline 请求 ≥3000 根空返 → 默认 count 封顶 2000;盘后保鲜只取近端小 count。

不修则盘后 20:20 每晚保鲜吃 8000 默认 → 空返 degraded、不再加新 bar(数据虽已回填但停更)。
"""
from __future__ import annotations

import inspect

import pytest

from src.services.market import index_daily_service as ids
from src.services.providers.tencent_index_kline_service import fetch_index_daily

pytestmark = pytest.mark.unit


def test_fetch_index_daily_default_count_capped():
    default = inspect.signature(fetch_index_daily).parameters["count"].default
    assert default <= 2000  # ≥3000 腾讯空返


def test_sync_index_daily_default_count_capped():
    # sync 的 count 透传给 fetch → 默认也须 ≤2000(否则 sync_index_daily() 全量拉/首回填空返)
    default = inspect.signature(ids.sync_index_daily).parameters["count"].default
    assert default <= 2000


def test_refresh_passes_small_count_not_bulk(monkeypatch):
    seen: dict = {}

    def fake_fetch(code, **kwargs):
        seen["count"] = kwargs.get("count")
        return []

    monkeypatch.setattr(ids, "fetch_index_daily", fake_fetch)
    monkeypatch.setattr(ids._STORE, "upsert_index_daily", lambda rows: len(rows))
    ids.refresh_index_daily_today(days_back=5)
    assert seen["count"] is not None and seen["count"] <= 100  # 保鲜取近端、不吃大 count(防每晚空转 degraded)
