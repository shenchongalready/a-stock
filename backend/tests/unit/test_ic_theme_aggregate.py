"""⑮ factor catalog IC 关联 + ㉒ themes 聚合(member_count/avg_pct_chg)。无真库。"""
from __future__ import annotations

from datetime import date

import pytest

import src.services.factor.factor_zoo_service as fz
import src.services.ops.theme_service as ts
from src.services.factor.factor_validation_identity import (
    CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    canonical_factor_validation_cache_key,
)

pytestmark = pytest.mark.unit


class _F:
    def __init__(self, fid):
        self.fid = fid

    def to_dict(self):
        return {"id": self.fid, "zoo": "core", "nickname": self.fid}


# ─────────────── ⑮ IC 关联(诚实 as_of/horizon/available) ───────────────
def test_catalog_attaches_ic_with_as_of_and_batch_once(monkeypatch):
    monkeypatch.setattr(fz, "list_factors", lambda **k: [_F("pe_ttm"), _F("academic_carhart_mom"), _F("no_ic")])
    calls = {"n": 0}

    def fake_batch(**kwargs):
        calls["n"] += 1
        assert set(kwargs["factors"]) == {
            canonical_factor_validation_cache_key("pe_ttm"),
            canonical_factor_validation_cache_key("academic_carhart_mom"),
            canonical_factor_validation_cache_key("no_ic"),
        }
        return [
            {
                "factor": canonical_factor_validation_cache_key("pe_ttm"),
                "trade_date": date(2026, 6, 10),
                "rank_ic": 0.05,
                "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
            },
            {
                "factor": canonical_factor_validation_cache_key("pe_ttm"),
                "trade_date": date(2026, 6, 9),
                "rank_ic": -0.02,
                "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
            },
            {
                "factor": canonical_factor_validation_cache_key("academic_carhart_mom"),
                "trade_date": date(2026, 6, 10),
                "rank_ic": 0.08,
                "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
            },
        ]

    monkeypatch.setattr(fz._HISTORICAL_STORE, "list_factor_validation_daily_stats_batch", fake_batch)
    rows = {r["id"]: r for r in fz.factor_catalog()["rows"]}
    assert calls["n"] == 1  # N+1 守:批量单查
    assert rows["pe_ttm"]["mean_rank_ic"] == 0.015 and rows["pe_ttm"]["positive_rank_ic_ratio"] == 0.5
    assert rows["pe_ttm"]["ic_as_of"] == "2026-06-10" and rows["pe_ttm"]["ic_horizon_days"] == 20  # 验证至日 + 前瞻窗
    assert rows["pe_ttm"]["query_version"] == CANONICAL_FACTOR_VALIDATION_QUERY_VERSION
    assert rows["academic_carhart_mom"]["query_version"] == CANONICAL_FACTOR_VALIDATION_QUERY_VERSION
    assert rows["pe_ttm"]["ic_available"] is True and "滚动前瞻验证" in rows["pe_ttm"]["ic_note"]


def test_catalog_missing_ic_is_null_not_fake(monkeypatch):
    monkeypatch.setattr(fz, "list_factors", lambda **k: [_F("no_ic")])
    monkeypatch.setattr(fz._HISTORICAL_STORE, "list_factor_validation_daily_stats_batch", lambda **k: [])
    r = fz.factor_catalog()["rows"][0]
    assert r["mean_rank_ic"] is None and r["positive_rank_ic_ratio"] is None
    assert r["ic_as_of"] is None and r["ic_available"] is False  # 不塞假 IC
    assert r["query_version"] is None  # 无验证行不冒充 catalog 当前代码版本


def test_catalog_ic_degrades_on_store_error(monkeypatch):
    monkeypatch.setattr(fz, "list_factors", lambda **k: [_F("pe_ttm")])
    monkeypatch.setattr(fz._HISTORICAL_STORE, "list_factor_validation_daily_stats_batch", lambda **k: (_ for _ in ()).throw(RuntimeError("no table")))
    r = fz.factor_catalog()["rows"][0]
    assert r["ic_available"] is False and r["mean_rank_ic"] is None  # 表缺/异常→诚实 false、不阻断 catalog


# ─────────────── ㉒ themes 聚合 ───────────────
def test_list_themes_member_count_and_avg(monkeypatch):
    def fake_fetch(sql, params):
        if "FROM themes" in sql:
            return [{"id": 1, "name": "AI"}, {"id": 2, "name": "空组"}]
        return [{"theme_id": 1, "member_count": 3, "avg_pct_chg": 4.0}]  # 主题2 无成员→不在结果

    monkeypatch.setattr(ts, "fetch_all", fake_fetch)
    out = {t["id"]: t for t in ts.list_themes(1)}
    assert out[1]["member_count"] == 3 and out[1]["avg_pct_chg"] == 4.0
    assert out[2]["member_count"] == 0 and out[2]["avg_pct_chg"] is None  # 无成员 → null


def test_theme_stats_sql_counts_all_but_avg_skips_missing(monkeypatch):
    cap: dict = {}

    def fake_fetch(sql, params):
        if "FROM themes" in sql:
            return [{"id": 1, "name": "AI"}]
        cap["sql"] = sql
        cap["params"] = params
        return []

    monkeypatch.setattr(ts, "fetch_all", fake_fetch)
    ts.list_themes(1)
    # COUNT(*)=全成员照实;AVG(q.pct_chg) 自动跳 NULL=剔无行情成员;LATERAL 取最新;ANY 批量单查防 N+1。
    assert "COUNT(*)" in cap["sql"] and "AVG(q.pct_chg)" in cap["sql"]
    assert "LEFT JOIN LATERAL" in cap["sql"] and "= ANY(:theme_ids)" in cap["sql"]
    assert cap["params"]["theme_ids"] == [1]


def test_theme_stats_single_query_no_per_theme_n_plus_1(monkeypatch):
    calls = {"n": 0}

    def fake_fetch(sql, params):
        calls["n"] += 1
        if "theme_members" in sql:
            return []
        return [{"id": 1}, {"id": 2}, {"id": 3}]

    monkeypatch.setattr(ts, "fetch_all", fake_fetch)
    ts.list_themes(1)
    assert calls["n"] == 2  # themes 1 + stats 1(非 per-主题 3 次)
