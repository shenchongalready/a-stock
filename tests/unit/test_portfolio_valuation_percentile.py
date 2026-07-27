"""BE-HANDOFF-013 ④ 组合估值分位(B 型:code A 型逻辑、无真库;批量查 perf 走 Codex EXPLAIN 门)。

守卫:批量单查无 per-股 N+1、Σ权重×个股分位、缺数据股剔除+权重重归一(不被低估)、coverage 诚实标计入市值占比。
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest

pytestmark = pytest.mark.unit


# ─────────────── store 层:批量 SQL(ANY + trade_date 窗) ───────────────
from src.repositories import timescale_historical_validation_mixin as vm
from src.repositories.timescale_store import TimescaleHistoricalStore


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, capture, rows):
        self._capture = capture
        self._rows = rows

    def execute(self, statement, params):
        self._capture.append((str(statement), dict(params)))
        return _FakeResult(self._rows)


def test_daily_basic_history_batch_sql_uses_any_and_date_window(monkeypatch):
    cap: list = []

    @contextmanager
    def _scope():
        yield _FakeSession(cap, [{"ts_code": "000001.SZ", "trade_date": "2026-06-30", "pe_ttm": 10}])

    monkeypatch.setattr(vm, "session_scope", _scope)
    out = TimescaleHistoricalStore().daily_basic_history_for_codes(ts_codes=["000001.sz"], start_date="2023-06-30")
    sql, params = cap[0]
    assert "ts_code = ANY(:ts_codes)" in sql and "trade_date >= :start_date" in sql  # 批量单查、非 per-股
    assert "FROM ts_daily_basic" in sql
    assert params["ts_codes"] == ["000001.SZ"] and params["start_date"] == "2023-06-30"
    assert out == [{"ts_code": "000001.SZ", "trade_date": "2026-06-30", "pe_ttm": 10}]


# ─────────────── service 层:组合分位/重归一/coverage/N+1 ───────────────
from src.services.stock import analytics_service as svc
from src.services.account import account_workspace_service as aws


def _patch(monkeypatch, *, positions, history, calls):
    monkeypatch.setattr(aws, "account_analysis_overview", lambda uid, aid, realtime=False: {"positions": positions})

    def fake_hist(*, ts_codes, start_date):
        calls["n"] += 1
        calls["codes"] = ts_codes
        return history

    monkeypatch.setattr(svc._TIMESCALE_STORE, "daily_basic_history_for_codes", fake_hist)


def test_portfolio_percentile_weighted_and_single_batch(monkeypatch):
    calls = {"n": 0}
    _patch(
        monkeypatch,
        positions=[{"ts_code": "A", "weight": 0.5}, {"ts_code": "B", "weight": 0.5}],
        history=[
            {"ts_code": "A", "trade_date": "2026-06-30", "pe_ttm": 10},  # current=10
            {"ts_code": "A", "trade_date": "2025-06-30", "pe_ttm": 30},  # 分位=count(≤10)/2=0.5
            {"ts_code": "B", "trade_date": "2026-06-30", "pe_ttm": 50},  # current=50
            {"ts_code": "B", "trade_date": "2025-06-30", "pe_ttm": 20},  # 分位=2/2=1.0
        ],
        calls=calls,
    )
    out = svc.portfolio_valuation_percentile(1, 7)
    assert calls["n"] == 1  # 一次批量、无 per-股 N+1
    assert out["portfolio_percentiles"]["pe_ttm"] == 0.75  # 0.5×0.5 + 1.0×0.5
    assert out["coverage"] == 1.0 and out["holdings"] == 2 and out["covered_holdings"] == 2


def test_portfolio_percentile_reweights_when_metric_missing(monkeypatch):
    calls = {"n": 0}
    # A 有 pb、B 无 pb → pb 只对 A 归一(重归一后=A 的分位),pb 覆盖率=A 权重占比。
    _patch(
        monkeypatch,
        positions=[{"ts_code": "A", "weight": 0.5}, {"ts_code": "B", "weight": 0.5}],
        history=[
            {"ts_code": "A", "trade_date": "2026-06-30", "pb": 1.0},
            {"ts_code": "A", "trade_date": "2025-06-30", "pb": 3.0},  # A pb current=1.0 → 分位 1/2=0.5
            {"ts_code": "B", "trade_date": "2026-06-30", "ps_ttm": 9},  # B 无 pb
        ],
        calls=calls,
    )
    out = svc.portfolio_valuation_percentile(1, 7)
    assert out["portfolio_percentiles"]["pb"] == 0.5  # 缺数据股剔除、只对 A 重归一(不被 B 缺失低估)
    assert out["coverage_by_metric"]["pb"] == 0.5  # 诚实标:pb 只覆盖 50% 权重


def test_portfolio_percentile_coverage_drops_missing_history_stock(monkeypatch):
    calls = {"n": 0}
    # C 完全无 history → coverage 反映只 A 计入。
    _patch(
        monkeypatch,
        positions=[{"ts_code": "A", "weight": 0.7}, {"ts_code": "C", "weight": 0.3}],
        history=[
            {"ts_code": "A", "trade_date": "2026-06-30", "pe_ttm": 10},
            {"ts_code": "A", "trade_date": "2025-06-30", "pe_ttm": 30},
        ],
        calls=calls,
    )
    out = svc.portfolio_valuation_percentile(1, 7)
    assert out["coverage"] == 0.7 and out["covered_holdings"] == 1  # C 无数据剔除,coverage=计入市值 0.7
    assert out["portfolio_percentiles"]["pe_ttm"] == 0.5  # 只 A 归一


def test_portfolio_percentile_empty_holdings(monkeypatch):
    monkeypatch.setattr(aws, "account_analysis_overview", lambda uid, aid, realtime=False: {"positions": []})
    boom = lambda **kw: (_ for _ in ()).throw(AssertionError("空持仓不该查库"))
    monkeypatch.setattr(svc._TIMESCALE_STORE, "daily_basic_history_for_codes", boom)
    out = svc.portfolio_valuation_percentile(1, 7)
    assert out == {"account_id": 7, "window_days": 365 * 3, "holdings": 0, "covered_holdings": 0,
                   "coverage": 0.0, "portfolio_percentiles": {}, "coverage_by_metric": {}}
