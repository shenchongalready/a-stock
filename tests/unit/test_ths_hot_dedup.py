"""A-2(S-2) 热榜去重 · 实时路径 fetch_hot_stocks 按 ts_code 保序去重(保留首次出现)。无真库。

定位:写入端 upsert ON CONFLICT / 缓存读单快照均正确;真凶=实时路径透传上游重复行、无去重兜底。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import src.services.providers.ths_hot_service as svc

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _bypass_shared_live_cache(monkeypatch):
    monkeypatch.setattr(
        svc,
        "load_live_success",
        lambda _key, producer, **_kwargs: SimpleNamespace(value=producer(), hit=False),
    )


def _upstream(rows: list[dict]) -> bytes:
    return json.dumps({"status_code": 0, "data": {"stock_list": rows}}).encode("utf-8")


def test_fetch_hot_stocks_dedups_by_ts_code_keeps_first_order(monkeypatch):
    # 上游含重复 600584(order 1 与 3)→ 只留首次(order 1·热度排序更前);顺序不变
    monkeypatch.setattr(svc, "_persist_hot_stocks", lambda rows, **k: 0)
    monkeypatch.setattr(
        svc,
        "_http_get",
        lambda url, **k: _upstream(
            [
                {"code": "600584", "market": 17, "name": "长电科技", "order": 1, "rate": "100", "rise_and_fall": 2.0},
                {"code": "000001", "market": 33, "name": "平安银行", "order": 2, "rate": "90"},
                {"code": "600584", "market": 17, "name": "长电科技", "order": 3, "rate": "80", "rise_and_fall": 9.9},
                {"code": "300750", "market": 33, "name": "宁德时代", "order": 4, "rate": "70"},
            ]
        ),
    )
    out = svc.fetch_hot_stocks(hot_type="hour", limit=50)
    codes = [r["ts_code"] for r in out]
    assert codes == ["600584.SH", "000001.SZ", "300750.SZ"]  # 唯一且保序
    assert len(codes) == len(set(codes))  # 同一响应 ts_code 唯一
    kept = next(r for r in out if r["ts_code"] == "600584.SH")
    assert kept["order"] == 1 and kept["pct_chg"] == 2.0  # 保留首次出现(非 order 3 那条)


def test_concepts_summary_no_double_count_after_dedup(monkeypatch):
    # concepts 聚合输入=fetch_hot_stocks 输出 → 源头去重后同股概念不再重复计数
    monkeypatch.setattr(svc, "_persist_hot_stocks", lambda rows, **k: 0)
    monkeypatch.setattr(
        svc,
        "_http_get",
        lambda url, **k: _upstream(
            [
                {"code": "600584", "market": 17, "name": "长电科技", "order": 1, "rate": "100", "tag": {"concept_tag": ["先进封装"]}},
                {"code": "600584", "market": 17, "name": "长电科技", "order": 2, "rate": "90", "tag": {"concept_tag": ["先进封装"]}},
            ]
        ),
    )
    rows = svc.fetch_hot_stocks(hot_type="hour", limit=50)
    summary = svc.hot_concepts_summary(rows)
    ent = next(e for e in summary if e["concept"] == "先进封装")
    assert ent["count"] == 1 and len(ent["stocks"]) == 1  # 不再重复计数
