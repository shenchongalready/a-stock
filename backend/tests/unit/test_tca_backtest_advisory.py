from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from src.quant.tca.backtest import backtest_trade_cost
from src.services.stock import quant_backtest_service


pytestmark = pytest.mark.unit


def test_componentized_backtest_cost_uses_date_aware_stamp_tax() -> None:
    before_cut = backtest_trade_cost(
        as_of=date(2023, 8, 27),
        side="sell",
        notional=1_000_000,
        price=10.0,
        high=10.2,
        low=9.8,
        adv_notional=100_000_000,
        sigma=0.02,
        mode="componentized",
    )
    after_cut = backtest_trade_cost(
        as_of=date(2023, 8, 28),
        side="sell",
        notional=1_000_000,
        price=10.0,
        high=10.2,
        low=9.8,
        adv_notional=100_000_000,
        sigma=0.02,
        mode="componentized",
    )

    assert before_cut["status"] == "ok"
    assert before_cut["components"]["explicit_fee"]["components"]["stamp_tax"] == pytest.approx(1_000.0)
    assert after_cut["components"]["explicit_fee"]["components"]["stamp_tax"] == pytest.approx(500.0)
    assert before_cut["cost"] - after_cut["cost"] == pytest.approx(500.0)


def test_legacy_flat_backtest_cost_uses_date_aware_stamp_tax_without_estimates() -> None:
    before_cut = backtest_trade_cost(
        as_of=date(2023, 8, 27),
        side="sell",
        notional=1_000_000,
        mode="legacy_flat",
        legacy_commission_rate=0.0,
        legacy_slippage_rate=0.0,
    )
    after_cut = backtest_trade_cost(
        as_of=date(2023, 8, 28),
        side="sell",
        notional=1_000_000,
        mode="legacy_flat",
        legacy_commission_rate=0.0,
        legacy_slippage_rate=0.0,
    )

    assert before_cut["mode"] == "legacy_flat"
    assert after_cut["mode"] == "legacy_flat"
    assert before_cut["components"]["explicit_fee"]["components"]["stamp_tax"] == pytest.approx(1_000.0)
    assert after_cut["components"]["explicit_fee"]["components"]["stamp_tax"] == pytest.approx(500.0)
    assert before_cut["cost"] - after_cut["cost"] == pytest.approx(500.0)
    assert "spread" not in before_cut["components"]
    assert "market_impact" not in before_cut["components"]
    assert before_cut["components"]["flat_slippage"]["cost"] == pytest.approx(0.0)


def test_componentized_backtest_reports_insufficient_without_fallback() -> None:
    result = backtest_trade_cost(
        as_of=date(2026, 1, 5),
        side="buy",
        notional=1_000_000,
        price=10.0,
        high=None,
        low=None,
        adv_notional=None,
        sigma=None,
        mode="componentized",
    )

    assert result["status"] == "partial"
    assert set(result["missing_components"]) == {"spread", "market_impact"}
    assert result["components"]["spread"]["status"] == "insufficient"
    assert result["components"]["market_impact"]["status"] == "insufficient"
    assert result["component_costs"] == {"explicit_fee": pytest.approx(300.0)}


def test_quant_backtest_legacy_shape_preserved_and_componentized_additive() -> None:
    idx = pd.date_range("2026-01-01", periods=4, freq="D")
    close = pd.DataFrame({"000001.SZ": [10.0, 11.0, 12.0, 13.0]}, index=idx)
    signal = pd.DataFrame({"000001.SZ": [1.0, 1.0, 0.0, 0.0]}, index=idx)
    limit = pd.DataFrame({"000001.SZ": [False, False, False, False]}, index=idx)
    high = close * 1.01
    low = close * 0.99
    amount = pd.DataFrame({"000001.SZ": [100_000_000.0] * 4}, index=idx)

    legacy_equity, _, legacy_execution = quant_backtest_service._simulate_a_share_execution(
        signal=signal,
        close=close,
        limit_up=limit,
        limit_down=limit,
        initial_capital=1_000_000.0,
        high=high,
        low=low,
        amount=amount,
        cost_mode="legacy_flat",
    )
    component_equity, _, component_execution = quant_backtest_service._simulate_a_share_execution(
        signal=signal,
        close=close,
        limit_up=limit,
        limit_down=limit,
        initial_capital=1_000_000.0,
        high=high,
        low=low,
        amount=amount,
        cost_mode="componentized",
    )

    assert legacy_execution["transaction_cost"] == pytest.approx(2_100.0)
    assert legacy_execution["cost_breakdown"]["mode"] == "legacy_flat"
    assert legacy_execution["cost_breakdown"]["components"]["flat_slippage"] == pytest.approx(1_000.0)
    assert component_execution["cost_breakdown"]["mode"] == "componentized"
    assert component_execution["cost_breakdown"]["components"]["spread"] > 0
    assert component_execution["cost_breakdown"]["components"]["explicit_fee"] > 0
    assert "t_plus_one" in component_execution and "transaction_cost" in component_execution
    assert component_equity.iloc[-1] != pytest.approx(legacy_equity.iloc[-1])
