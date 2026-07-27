"""任务④ breadth — service logic (no DB): ratio, coverage signal, boundary, date resolution.

The COUNT correctness (SQL) is the Codex real-DB gate (sample vs hand SQL). These cover the
Python: adv_dec_ratio, limit_data_status, the null-boundary SQL, and date defaulting.
"""
from __future__ import annotations

from datetime import date

import pytest

from src.services.market import market_breadth_service as mbs

pytestmark = pytest.mark.unit


def _agg(**kw) -> dict:
    base = {
        "advancing": 0, "declining": 0, "unchanged": 0,
        "limit_up": 0, "limit_down": 0, "total": 0, "limit_rows": 0,
    }
    base.update(kw)
    return base


def test_breadth_shape_ratio_and_coverage_ok(monkeypatch):
    captured: dict = {}

    def fake_fetch_one(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return _agg(advancing=1500, declining=1000, unchanged=200,
                    limit_up=40, limit_down=12, total=2700, limit_rows=2700)

    monkeypatch.setattr(mbs, "fetch_one", fake_fetch_one)
    out = mbs.compute_market_breadth(date="2026-06-18")

    assert out["trade_date"] == "2026-06-18"
    assert (out["advancing"], out["declining"], out["unchanged"]) == (1500, 1000, 200)
    assert (out["limit_up"], out["limit_down"], out["total"]) == (40, 12, 2700)
    assert out["adv_dec_ratio"] == 1.5
    assert out["limit_rows"] == 2700
    assert out["limit_data_status"] == "ok"  # limit_rows >= total
    assert captured["params"]["trade_date"] == date(2026, 6, 18)
    # SQL: 新股首日 null boundary + limit logic + coverage signal
    sql = captured["sql"]
    assert "pct_chg IS NOT NULL" in sql
    assert "LEFT JOIN ts_daily_limits" in sql
    assert "q.close >= l.up_limit" in sql and "q.close <= l.down_limit" in sql
    assert "FILTER (WHERE l.ts_code IS NOT NULL)" in sql  # limit_rows = coverage count
    assert "count(*) FILTER (WHERE q.pct_chg > 0)" in sql  # advancing


def test_adv_dec_ratio_none_when_no_decliners(monkeypatch):
    monkeypatch.setattr(mbs, "fetch_one", lambda sql, params: _agg(advancing=100, declining=0, total=100, limit_rows=100))
    assert mbs.compute_market_breadth(date="2026-06-18")["adv_dec_ratio"] is None


def test_limit_data_status_partial_and_missing(monkeypatch):
    monkeypatch.setattr(mbs, "fetch_one", lambda sql, params: _agg(total=2700, limit_rows=1000))
    assert mbs.compute_market_breadth(date="2026-06-18")["limit_data_status"] == "partial"
    monkeypatch.setattr(mbs, "fetch_one", lambda sql, params: _agg(total=2700, limit_rows=0))
    assert mbs.compute_market_breadth(date="2026-06-18")["limit_data_status"] == "missing"


def test_explicit_date_skips_latest_lookup(monkeypatch):
    calls = {"fetch_val": 0}
    monkeypatch.setattr(mbs, "fetch_val", lambda sql: calls.__setitem__("fetch_val", calls["fetch_val"] + 1) or date(2026, 1, 1))
    monkeypatch.setattr(mbs, "fetch_one", lambda sql, params: _agg(total=10, limit_rows=10))
    mbs.compute_market_breadth(date="2026-06-18")
    assert calls["fetch_val"] == 0  # explicit date → no MAX(trade_date) query


def test_default_date_resolves_latest(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(mbs, "fetch_val", lambda sql: date(2026, 6, 18))
    monkeypatch.setattr(mbs, "fetch_one", lambda sql, params: captured.update(params=params) or _agg(total=5, limit_rows=5))
    out = mbs.compute_market_breadth()
    assert out["trade_date"] == "2026-06-18"
    assert captured["params"]["trade_date"] == date(2026, 6, 18)


def test_no_data_returns_empty_missing(monkeypatch):
    monkeypatch.setattr(mbs, "fetch_val", lambda sql: None)
    out = mbs.compute_market_breadth()
    assert out["trade_date"] is None and out["total"] == 0
    assert out["adv_dec_ratio"] is None and out["limit_data_status"] == "missing"


def test_invalid_date_raises():
    with pytest.raises(ValueError):
        mbs.compute_market_breadth(date="not-a-date")
