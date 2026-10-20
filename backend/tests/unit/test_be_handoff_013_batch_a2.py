"""BE-HANDOFF-013 Batch A2 · 聚合 4 项(②③⑯⑱、无真库);④ 组合估值分位另提方案后单开。

重点守卫:② yoy 负/零基数→None 诚实;③ today_pnl 一次批量(无 per-股 N+1)+缺行情跳过;
⑯ style_tilts 数值映射;⑱ 概念聚合全成员均值。
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit


# ─────────────── ② 精确 yoy(去年同季度 end_date 匹配、负零基数诚实) ───────────────
from src.services.stock import analytics_service


def _trends(monkeypatch, store_rows):
    monkeypatch.setattr(analytics_service._FUNDAMENTAL_STORE, "list_financial_indicators", lambda **kw: store_rows)
    return analytics_service.analyze_financial_trends("000001.SZ")


def test_yoy_normal_same_quarter_last_year(monkeypatch):
    out = _trends(monkeypatch, [{"end_date": date(2026, 3, 31), "roe": 12.0}, {"end_date": date(2025, 3, 31), "roe": 10.0}])
    latest = out["series"][-1]  # 时间正序、末位为最新期 2026Q1
    assert latest["end_date"] == date(2026, 3, 31)
    assert latest["yoy"]["roe"] == 20.0  # (12-10)/10*100


@pytest.mark.parametrize("base", [-5.0, 0.0])
def test_yoy_nonpositive_base_is_none(monkeypatch, base):
    out = _trends(monkeypatch, [{"end_date": date(2026, 3, 31), "roe": 12.0}, {"end_date": date(2025, 3, 31), "roe": base}])
    assert out["series"][-1]["yoy"]["roe"] is None  # 去年基数 ≤0 → 诚实 None,不出爆炸值/误导符号


def test_yoy_missing_prior_year_is_none(monkeypatch):
    out = _trends(monkeypatch, [{"end_date": date(2026, 3, 31), "roe": 12.0}])
    assert out["series"][-1]["yoy"]["roe"] is None  # 无去年同期 → None


def test_yoy_matches_by_quarter_not_adjacent(monkeypatch):
    # 相邻期(2026Q1 vs 2025Q4)不算 yoy;只匹配 2026Q1 vs 2025Q1(同季度)。
    rows = [
        {"end_date": date(2026, 3, 31), "roe": 15.0},
        {"end_date": date(2025, 12, 31), "roe": 8.0},
        {"end_date": date(2025, 3, 31), "roe": 10.0},
    ]
    out = _trends(monkeypatch, rows)
    q1_2026 = next(s for s in out["series"] if s["end_date"] == date(2026, 3, 31))
    assert q1_2026["yoy"]["roe"] == 50.0  # vs 2025Q1(10)、非 2025Q4(8)


# ─────────────── ③ today_pnl(一次批量、缺行情跳过、诚实覆盖率) ───────────────
from src.services.account import account_workspace_service as aws


def _pos(ts_code, qty, latest_price):
    return {"ts_code": ts_code, "stock_name": ts_code, "quantity": qty, "avg_cost": 9.0, "market_value": 1000,
            "floating_pnl": 100, "latest_price": latest_price, "price_source": "realtime", "quote_time": None,
            "account_id": 1, "account_name": "acc", "cash_balance": 0}


def test_today_pnl_single_batch_no_n_plus_1_and_skips_missing(monkeypatch):
    positions = [_pos("000001.SZ", 100, 11.0), _pos("600000.SH", 50, 20.0)]
    calls = {"n": 0}

    def fake_quotes(codes):
        calls["n"] += 1
        assert set(codes) == {"000001.SZ", "600000.SH"}
        return {"000001.SZ": {"pre_close": 10.0}}  # 600000.SH 缺昨收 → 跳过

    monkeypatch.setattr(aws, "list_accounts", lambda uid: [{"id": 1, "account_name": "acc", "cash_balance": 0}])
    monkeypatch.setattr(aws, "list_positions", lambda *a, **k: positions)
    monkeypatch.setattr(aws, "latest_daily_quote_by_codes", fake_quotes)

    out = aws.account_overview(1)
    assert calls["n"] == 1  # 昨收一次批量、无 per-股 N+1
    assert out["today_pnl"] == Decimal("100")  # 100×(11−10);600000 缺行情跳过、不造 0
    assert out["today_pnl_coverage"] == {"covered": 1, "total": 2}  # 诚实标覆盖率


def test_today_pnl_none_when_no_coverage(monkeypatch):
    monkeypatch.setattr(aws, "list_accounts", lambda uid: [{"id": 1, "account_name": "acc", "cash_balance": 0}])
    monkeypatch.setattr(aws, "list_positions", lambda *a, **k: [_pos("000001.SZ", 100, 11.0)])
    monkeypatch.setattr(aws, "latest_daily_quote_by_codes", lambda codes: {})  # 全缺昨收
    out = aws.account_overview(1)
    assert out["today_pnl"] is None  # 无覆盖 → None(不造 0、诚实)
    assert out["today_pnl_coverage"] == {"covered": 0, "total": 1}


# ─────────────── ⑯ style_tilts 数值化(重组已算 spread) ───────────────
from src.services.market.market_regime_service import _style_tilts_detail


def test_style_tilts_detail_maps_spreads():
    assert _style_tilts_detail(["small_cap", "value"], small_spread=2.5, value_spread=-1.0) == [
        {"label": "small_cap", "value": 2.5},
        {"label": "value", "value": -1.0},
    ]
    assert _style_tilts_detail(["large_cap", "growth"], small_spread=-3.0, value_spread=1.5) == [
        {"label": "large_cap", "value": -3.0},
        {"label": "growth", "value": 1.5},
    ]


def test_style_tilts_detail_leader_and_balanced_have_none_value():
    assert _style_tilts_detail(["resource_cycle"], small_spread=2.0, value_spread=1.0) == [{"label": "resource_cycle", "value": None}]
    assert _style_tilts_detail(["balanced"], small_spread=None, value_spread=None) == [{"label": "balanced", "value": None}]


# ─────────────── ⑱ 概念聚合涨跌%(全成员均值、无查) ───────────────
from src.services.providers import ths_hot_service as ths


def test_concept_avg_pct_chg_over_all_members():
    rows = [
        {"concept_tags": ["AI"], "ts_code": "1", "pct_chg": 5.0},
        {"concept_tags": ["AI"], "ts_code": "2", "pct_chg": 3.0},
        {"concept_tags": ["AI", "X"], "ts_code": "3", "pct_chg": None},  # 无 pct 不计入均值
    ]
    out = {e["concept"]: e for e in ths.hot_concepts_summary(rows)}
    assert out["AI"]["avg_pct_chg"] == 4.0 and out["AI"]["count"] == 3  # (5+3)/2、count 含全 3
    assert out["X"]["avg_pct_chg"] is None  # 唯一成员无 pct → None(诚实)
    assert "_pct_sum" not in out["AI"] and "_pct_n" not in out["AI"]  # 内部累加字段已清


def test_concept_avg_uses_all_members_beyond_displayed_8():
    # stocks 展示截断 8,但均值须覆盖全成员(此处 10 只全 2.0)。
    rows = [{"concept_tags": ["AI"], "ts_code": str(i), "pct_chg": 2.0} for i in range(10)]
    out = {e["concept"]: e for e in ths.hot_concepts_summary(rows)}
    assert out["AI"]["avg_pct_chg"] == 2.0 and out["AI"]["count"] == 10 and len(out["AI"]["stocks"]) == 8
