from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pandas as pd
import pytest

from src.services.market.price_adjustment_service import adjust_quotes_from_rows, complete_qfq_rows


pytestmark = pytest.mark.unit

_CODE = "000001.SZ"


def _split_sample(*, missing_factor_day: int | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """30 bars with a 2-for-1 split on the last day and a smooth qfq trend."""
    start = date(2026, 1, 1)
    chronological_quotes: list[dict[str, Any]] = []
    chronological_factors: list[dict[str, Any]] = []
    for day in range(30):
        trade_date = start + timedelta(days=day)
        close = float(72 + day) if day < 29 else 50.0
        chronological_quotes.append(
            {
                "ts_code": _CODE,
                "trade_date": trade_date,
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "pre_close": close,
                "pct_chg": 0.0,
                "vol": 10_000.0,
                "amount": close * 10_000.0,
            }
        )
        if day != missing_factor_day:
            chronological_factors.append(
                {"ts_code": _CODE, "trade_date": trade_date, "adj_factor": 1.0 if day < 29 else 2.0}
            )
    adjustment = adjust_quotes_from_rows(
        _CODE,
        quote_rows=list(reversed(chronological_quotes)),
        factor_rows=list(reversed(chronological_factors)),
        mode="qfq",
    )
    return list(reversed(chronological_quotes)), adjustment


def _has_ma_death_cross(closes: list[float]) -> bool:
    from src.services.stock.technical_service import _sma

    fast = _sma(closes, 5)
    slow = _sma(closes, 20)
    return bool(fast[-2] >= slow[-2] and fast[-1] < slow[-1])


def test_qfq_30_bar_split_removes_raw_ma_death_cross(monkeypatch):
    from src.services.stock import technical_service

    _, adjustment = _split_sample()
    raw = [float(row["raw_close"]) for row in adjustment["rows"]]
    qfq = [float(row["close_adj"]) for row in adjustment["rows"]]

    assert _has_ma_death_cross(raw) is True
    assert _has_ma_death_cross(qfq) is False
    assert qfq[-2:] == pytest.approx([50.0, 50.0])

    monkeypatch.setattr(technical_service, "load_adjusted_quotes", lambda *_args, **_kwargs: adjustment)
    result = technical_service.detect_signals(_CODE)

    assert result["degraded"] is False
    assert "MA_DEATH_CROSS" not in {item["type"] for item in result["signals"]}
    assert result["price_adjustment_meta"]["price_basis"] == "qfq"


def test_missing_adj_factor_drops_entire_symbol_and_is_visible(monkeypatch, caplog):
    from src.services.stock import technical_service

    _, adjustment = _split_sample(missing_factor_day=12)
    eligible, meta = complete_qfq_rows(adjustment)

    assert eligible == []
    assert meta["degraded"] is True
    assert meta["missing_adj_factor_count"] == 1
    assert meta["dropped_symbol_count"] == 1

    monkeypatch.setattr(technical_service, "load_adjusted_quotes", lambda *_args, **_kwargs: adjustment)
    result = technical_service.detect_signals(_CODE)

    assert result["signals"] == []
    assert result["degraded"] is True
    assert result["reason"] == "前复权数据不足"
    assert technical_service.compute_indicators(_CODE)["price_adjust_mode"] == "qfq"
    assert result["degrade_reasons"][0]["stage"] == "adj_factor_coverage"


def test_legacy_backtests_use_qfq_for_signals_but_raw_for_execution(monkeypatch):
    from src.services.stock import backtest_service, technical_service

    _, adjustment = _split_sample()
    captured: dict[str, Any] = {}

    monkeypatch.setattr(backtest_service, "_load_series", lambda *_args, **_kwargs: adjustment["rows"])
    monkeypatch.setattr(backtest_service, "_backtest_tradable_gate", lambda *_args, **_kwargs: {"can_enter": True})
    monkeypatch.setattr(
        backtest_service,
        "_limit_flags",
        lambda rows, *_args, **_kwargs: ([False] * len(rows), [False] * len(rows), ["test"] * len(rows)),
    )
    monkeypatch.setattr(backtest_service, "_stock_name", lambda _code: "")
    monkeypatch.setattr(backtest_service, "_persist_backtest_result", lambda _result: {"rows": 1})

    def fake_run(ts_code, decisions, closes, dates, **_kwargs):
        captured["ma_decisions"] = list(decisions)
        captured["raw_closes"] = list(closes)
        return {"summary": {}, "equity_curve": [], "trades": [], "execution": {}}

    monkeypatch.setattr(backtest_service, "_run", fake_run)
    ma_result = backtest_service.backtest_ma_cross(_CODE, fast=5, slow=20)

    assert captured["raw_closes"][-2:] == [100.0, 50.0]
    assert captured["ma_decisions"][-2:] == [1, 1]
    assert ma_result["price_adjustment_meta"]["price_basis"] == "qfq"

    real_rsi = technical_service._rsi

    def capture_rsi(series, period):
        captured["rsi_input"] = list(series)
        return real_rsi(series, period)

    monkeypatch.setattr(technical_service, "_rsi", capture_rsi)
    backtest_service.backtest_rsi(_CODE, period=14)
    assert captured["rsi_input"][-2:] == pytest.approx([50.0, 50.0])


def test_quant_backtest_builds_signal_from_qfq_and_executes_on_raw(monkeypatch):
    from src.quant.data_adapter import market_rows_to_panel
    from src.services.stock import quant_backtest_service
    from src.services.stock.quant_backtest_market import field_panel

    _, adjustment = _split_sample()
    rows = [
        {
            **{key: value for key, value in row.items() if key != "vol"},
            "volume": row["vol"],
            "close_adj": row["close_adj"],
        }
        for row in adjustment["rows"]
    ]
    panel = market_rows_to_panel(rows)
    signal_close = field_panel(rows, "close_adj")
    captured: dict[str, Any] = {}

    def fake_execution(*, signal, close, **_kwargs):
        captured["signal"] = signal.copy()
        captured["execution_close"] = close.copy()
        equity = pd.Series(1_000_000.0, index=close.index)
        execution = {"blocked_orders": {}, "transaction_cost": 0.0, "cost_breakdown": {}}
        return equity, [], execution

    monkeypatch.setattr(quant_backtest_service, "_simulate_a_share_execution", fake_execution)
    monkeypatch.setattr(quant_backtest_service, "_validation_results", lambda **_kwargs: {})
    request = quant_backtest_service._backtest_payload(
        {
            "ts_codes": [_CODE],
            "start_date": "2026-01-01",
            "end_date": "2026-01-30",
            "params": {"fast": 5, "slow": 20},
        }
    )

    quant_backtest_service._run_ma_cross_long_only(
        panel=panel,
        signal_close=signal_close,
        limit_frames={},
        name_map={},
        request=request,
    )

    assert captured["execution_close"].iloc[-2:, 0].tolist() == [100.0, 50.0]
    assert captured["signal"].iloc[-2:, 0].tolist() == [1.0, 1.0]
    raw_fast = captured["execution_close"].rolling(5).mean()
    raw_slow = captured["execution_close"].rolling(20).mean()
    assert (raw_fast > raw_slow).iloc[-2:, 0].tolist() == [True, False]


def test_factor_zoo_loader_qfq_adjusts_ohlc_vwap_and_drops_bad_symbol(monkeypatch):
    from src.services.factor import factor_zoo_market, factor_zoo_service

    captured: dict[str, Any] = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = str(sql)
        captured["params"] = params
        return [
            {
                "ts_code": _CODE,
                "trade_date": date(2026, 1, 1),
                "open": 7.1,
                "high": 7.2,
                "low": 7.0,
                "close": 7.1,
                "volume": 1_000.0,
                "amount": 7_100.0,
                "_adj_factor": 1.0,
                "_anchor_adj_factor": 10.0,
            },
            {
                "ts_code": "000002.SZ",
                "trade_date": date(2026, 1, 1),
                "open": None,
                "high": None,
                "low": None,
                "close": None,
                "volume": 1_000.0,
                "amount": 1_000.0,
                "_adj_factor": None,
                "_anchor_adj_factor": 10.0,
            },
        ]

    monkeypatch.setattr(factor_zoo_market, "fetch_all", fake_fetch_all)
    rows, meta = factor_zoo_market.load_qfq_market_rows(
        ts_codes=[_CODE, "000002.SZ"],
        start_date=date(2026, 1, 10),
        end_date=date(2026, 1, 30),
        lookback_days=30,
        max_symbols=2,
    )

    sql = captured["sql"]
    assert "FIRST_VALUE(adj_factor)" in sql
    assert all(f"raw_{field} * adj_factor" in sql for field in ("open", "high", "low", "close"))
    assert "amount / NULLIF(volume, 0)" not in sql
    assert "COALESCE" not in sql.upper()
    assert factor_zoo_service.FACTOR_ZOO_QUERY_VERSION == "alpha_zoo_v2_unitfix"
    assert [row["ts_code"] for row in rows] == [_CODE]
    assert rows[0]["vwap"] == pytest.approx(7.1)
    assert rows[0]["vwap_adjustment_ratio"] == pytest.approx(0.1)
    assert not any(key.startswith("_") for key in rows[0])
    assert meta["degraded"] is True
    assert meta["dropped_symbol_count"] == 1
    assert meta["missing_adj_factor_rows"] == 1


def test_stock_analysis_raw_fallback_is_visible_degradation(monkeypatch):
    from src.workflows.stock_analysis import investment, nodes

    raw_quotes, adjustment = _split_sample(missing_factor_day=12)
    state: dict[str, Any] = {
        "ts_code": _CODE,
        "quotes": raw_quotes,
        "adjusted_quotes": {"ok": True, "data": adjustment},
    }
    nodes.calculate_indicators_node(state)

    indicators = state["indicators"]
    assert indicators["samples"] == 0
    assert indicators["ma5"] is None
    assert indicators["current_price"] == 50.0
    assert indicators["degraded"] is True
    assert "CalculateIndicatorsNode" in state["_degraded_nodes"]

    monkeypatch.setattr(investment, "_safe_context", lambda *_args, **_kwargs: {"ok": False})
    monkeypatch.setattr(investment, "list_news", lambda **_kwargs: [])
    monkeypatch.setattr(investment, "list_event_impacts", lambda **_kwargs: [])
    monkeypatch.setattr(investment, "list_announcement_insights", lambda *_args, **_kwargs: [])
    investment.load_investment_context_node(state)

    price = state["investment_context"]["price"]
    assert price["current_price"] == 50.0
    assert price["latest_adjusted_close"] is None
    assert price["pct_change_20d"] is None
    assert price["degraded"] is True
    assert "LoadInvestmentContextNode" in state["_degraded_nodes"]
