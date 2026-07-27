"""account_attribution_service — adapter map, market-value weights, cash as-of, DE-FAB (A-型 logic).

Real-DB latency/equivalence is not gated (replay cost evidence-gated per the ruling). These cover
the pure logic: engine linked_attribution → frontend attributionSchema (× 100, t_stat null),
market-value weights (qty × close / total_assets, sum ≤ 1 with cash as the un-attributed remainder),
cash@D, and the DE-FAB empty-states.
"""
from __future__ import annotations

from datetime import date

import pytest

from src.services.account import account_attribution_service as aas

pytestmark = pytest.mark.unit


def _report(factors, specific, residual, linked_return, missing=None):
    return {
        "linked_attribution": {
            "factor_contributions": [{"factor": n, "linked_active": v} for n, v in factors],
            "specific": {"linked_active": specific},
            "single_period_residual": {"linked_active": residual},
            "linked_return": linked_return,
        },
        "missing": missing or {},
        "reconciliation": {},
    }


def test_adapter_maps_linked_to_frontend_percent():
    report = _report([("Size", 0.0082), ("Momentum", 0.0061), ("Value", -0.0028)], 0.0086, 0.0004, 0.0214)
    out = aas.adapt_attribution_report(report, start=date(2025, 1, 1), end=date(2025, 12, 31))
    assert out["available"] is True
    assert out["factors"] == [
        {"name": "Size", "contribution": 0.82, "t_stat": None},        # 0.0082 × 100, t_stat null (DE-FAB)
        {"name": "Momentum", "contribution": 0.61, "t_stat": None},
        {"name": "Value", "contribution": -0.28, "t_stat": None},
    ]
    assert out["specific_return"] == 0.86   # 0.0086 × 100 → percent (FE pctMode=percent)
    assert out["total_excess"] == 2.14
    assert out["residual"] == 0.04
    assert "2025-01-01" in out["window"] and "2025-12-31" in out["window"]


def test_adapter_unavailable_when_no_factors():
    out = aas.adapt_attribution_report({"linked_attribution": {}, "missing": {}}, start=date(2025, 1, 1), end=date(2025, 2, 1))
    assert out["available"] is False
    assert out["factors"] == [] and out["window"] is None
    assert out["specific_return"] is None and out["total_excess"] is None
    assert "不可用" in out["note"]


def test_empty_helper_is_unavailable():
    out = aas._empty("no holdings in window")
    assert out["available"] is False and out["factors"] == []
    assert out["specific_return"] is None and "no holdings" in out["note"]


def test_cash_as_of_deposits_withdrawals_and_trades():
    cash_flows = [
        {"flow_type": "DEPOSIT", "amount": 100000, "flow_date": "2025-01-02"},
        {"flow_type": "WITHDRAWAL", "amount": 20000, "flow_date": "2025-03-01"},
        {"flow_type": "DEPOSIT", "amount": 50000, "flow_date": "2025-07-01"},  # after D → excluded
    ]
    trades = [
        {"side": "BUY", "amount": 30000, "fee": 30, "tax": 0, "trade_date": "2025-01-05"},
        {"side": "SELL", "amount": 10000, "fee": 10, "tax": 5, "trade_date": "2025-02-05"},
        {"side": "BUY", "amount": 99999, "fee": 1, "tax": 0, "trade_date": "2025-09-01"},  # after D → excluded
    ]
    d = date(2025, 6, 30)
    cash = aas._cash_as_of(cash_flows, aas._trades_on_or_before(trades, d), d)
    assert cash == pytest.approx(100000 - 20000 + (10000 - 10 - 5) - (30000 + 30))


def test_trades_on_or_before_filters_by_date():
    trades = [{"trade_date": "2025-01-05"}, {"trade_date": "2025-08-01"}, {"trade_date": None}]
    out = aas._trades_on_or_before(trades, date(2025, 6, 30))
    assert len(out) == 1 and out[0]["trade_date"] == "2025-01-05"


def test_build_holdings_market_value_weights_sum_under_one(monkeypatch):
    d = date(2025, 6, 30)
    # A 1000sh@10 = 10000 MV, B 500sh@20 = 10000 MV, cash 5000 → total_assets 25000
    monkeypatch.setattr(aas, "replay_account_positions",
                        lambda trades: {"A": {"quantity": 1000}, "B": {"quantity": 500}, "C": {"quantity": 0}})
    # perf F9(2026-07-10)后批量缝:_closes_for_boundaries(codes, boundaries) → {d: {code: close}}
    monkeypatch.setattr(aas, "_closes_for_boundaries", lambda codes, bs: {dd: {"A": 10.0, "B": 20.0} for dd in bs})
    monkeypatch.setattr(aas, "_cash_as_of", lambda cf, tr, dd: 5000.0)

    holdings = aas._build_holdings_by_date(trades=[], cash_flows=[], boundaries=[d])
    weights = holdings[d]
    assert weights["A"] == pytest.approx(10000 / 25000)  # 0.4
    assert weights["B"] == pytest.approx(10000 / 25000)
    assert sum(weights.values()) == pytest.approx(0.8)   # < 1: cash (0.2) is the un-attributed remainder
    assert "C" not in weights  # zero-quantity excluded


def test_holdings_state_keeps_total_assets_for_cash_only_account(monkeypatch):
    d = date(2025, 6, 30)
    monkeypatch.setattr(aas, "replay_account_positions", lambda _trades: {})
    monkeypatch.setattr(aas, "_cash_as_of", lambda _flows, _trades, _day: 1_000_000.0)

    state = aas._build_holdings_state_by_date([], [], [d])[d]

    assert state == {"weights": {}, "total_assets": 1_000_000.0}
    assert aas._build_holdings_by_date([], [], [d]) == {}  # attribution still treats cash-only as no holdings


def test_build_holdings_skips_stock_with_no_close(monkeypatch):
    d = date(2025, 6, 30)
    monkeypatch.setattr(aas, "replay_account_positions",
                        lambda trades: {"A": {"quantity": 1000}, "X": {"quantity": 100}})
    monkeypatch.setattr(aas, "_closes_for_boundaries", lambda codes, bs: {dd: {"A": 10.0} for dd in bs})  # X never traded → no close
    monkeypatch.setattr(aas, "_cash_as_of", lambda cf, tr, dd: 0.0)

    holdings = aas._build_holdings_by_date([], [], [d])
    assert "A" in holdings[d] and "X" not in holdings[d]  # X skipped, not zeroed into the denominator
