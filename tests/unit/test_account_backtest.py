"""⑤ account fixed-weight 净值回测 — 组装 / 空持仓诚实空洞 / coverage / adapter shape。

真库端到端(净值曲线/耗时)是 Codex 门;此处证 wire 逻辑:helper 输出 → 前端 backtestSchema
({metrics, equity, available} + passthrough),× 100 percent / sharpe 无量纲 / cash 余项 / DE-FAB 空洞。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.services.account import account_backtest_service as bts

pytestmark = pytest.mark.unit


def _summary() -> dict:
    return {
        "total_return": 0.0523, "annual_return": 0.06, "max_drawdown": -0.08,
        "volatility": 0.18, "sharpe": 1.2, "benchmark_return": 0.03, "excess_return": 0.0223,
        "start_date": "2026-01-02", "end_date": "2026-06-26", "samples": 2, "final_equity": 1.0523,
    }


def _curve() -> list[dict]:
    return [
        {"date": "2026-01-02", "equity": 1.0, "daily_return": 0.0, "active_weight": 0.7},
        {"date": "2026-06-26", "equity": 1.0523, "daily_return": 0.01, "active_weight": 0.7},
    ]


def _bench() -> dict:
    return {"ts_code": "000300.SH", "summary": {"total_return": 0.03},
            "equity_curve": [{"date": "2026-01-02", "equity": 1.0}, {"date": "2026-06-26", "equity": 1.03}]}


def _coverage() -> dict:
    return {"status": "partial", "missing_count": 1, "missing_codes": ["688981.SH"],
            "by_code": {"600519.SH": {"data_points": 120, "status": "ready"},
                        "688981.SH": {"data_points": 0, "status": "missing"}}}


def _rows() -> list[dict]:
    return [{"ts_code": "600519.SH", "stock_name": "贵州茅台", "target_weight": 0.6},
            {"ts_code": "688981.SH", "stock_name": None, "target_weight": 0.1}]


def test_adapter_metrics_equity_cash_provenance():
    out = bts.adapt_account_backtest(
        summary=_summary(), curve=_curve(), bench=_bench(), coverage=_coverage(), rows=_rows(),
        as_of=date(2026, 6, 26), start=date(2026, 1, 2), end=date(2026, 6, 26), benchmark="000300.SH",
    )
    assert out["available"] is True
    metrics = {m["key"]: m for m in out["metrics"]}
    # × 100 percent;sharpe 无量纲
    assert metrics["total_return"]["value"] == 5.23 and metrics["total_return"]["unit"] == "%"
    assert metrics["excess_return"]["value"] == 2.23
    assert metrics["max_drawdown"]["value"] == -8.0
    assert metrics["sharpe"]["value"] == 1.2 and metrics["sharpe"]["unit"] == ""
    # equity 点 {date, value}
    assert out["equity"] == [{"date": "2026-01-02", "value": 1.0}, {"date": "2026-06-26", "value": 1.0523}]
    # cash 余项 = 1 - Σw(0.7) = 0.3
    assert out["cash_weight"] == 0.3
    # provenance:实际数据起点 + as_of + benchmark
    assert out["provenance"]["data_start"] == "2026-01-02" and out["provenance"]["as_of"] == "2026-06-26"
    assert out["benchmark"]["ts_code"] == "000300.SH"


def test_adapter_coverage_and_positions_passthrough():
    out = bts.adapt_account_backtest(
        summary=_summary(), curve=_curve(), bench=_bench(), coverage=_coverage(), rows=_rows(),
        as_of=date(2026, 6, 26), start=date(2026, 1, 2), end=date(2026, 6, 26), benchmark="000300.SH",
    )
    assert out["coverage"]["status"] == "partial" and out["coverage"]["missing_count"] == 1
    pos = {p["ts_code"]: p for p in out["positions"]}
    assert pos["600519.SH"]["status"] == "ready" and pos["600519.SH"]["data_points"] == 120
    assert pos["688981.SH"]["status"] == "missing" and pos["688981.SH"]["stock_name"] is None


def test_metrics_skips_none_and_pct():
    m = {x["key"]: x for x in bts._metrics({"total_return": 0.1, "sharpe": 0.0})}
    assert m["total_return"]["value"] == 10.0 and m["total_return"]["unit"] == "%"
    assert m["sharpe"]["value"] == 0.0  # 0 是有效值(非 None)
    assert "excess_return" not in m and "max_drawdown" not in m  # None → 跳过


def test_rows_from_holdings_filters_and_names(monkeypatch):
    monkeypatch.setattr(bts, "get_stock_metadata_map", lambda codes: {"600519.SH": {"name": "贵州茅台"}})
    rows = bts._rows_from_holdings({"600519.SH": 0.6, "000001.SZ": 0.0, "x": -0.1})
    assert len(rows) == 1  # 仅 >0
    assert rows[0]["ts_code"] == "600519.SH" and rows[0]["stock_name"] == "贵州茅台" and rows[0]["target_weight"] == 0.6


def test_empty_holdings_honest_void(monkeypatch):
    monkeypatch.setattr(bts, "account_holdings_weights", lambda **k: {})
    out = bts.account_backtest_report(user_id=1, account_id=1, as_of="2026-06-26")
    assert out["available"] is False and out["metrics"] == [] and out["equity"] == []
    assert out["cash_weight"] is None and "不可用" in out["note"]
    assert out["provenance"]["as_of"] == "2026-06-26"  # 仍诚实标 as_of/benchmark


def test_empty_helper_shape():
    out = bts._empty("boom", benchmark="000300.SH", as_of=date(2026, 6, 26))
    assert out["available"] is False and out["equity"] == [] and out["metrics"] == []
    assert out["benchmark"]["ts_code"] == "000300.SH" and "boom" in out["note"]
