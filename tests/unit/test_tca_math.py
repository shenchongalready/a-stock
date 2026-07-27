from __future__ import annotations

import pytest

from src.quant.tca import (
    convex_impact_weight_cost_terms,
    explicit_fee_components,
    market_impact_cost,
    participation_rate,
    portfolio_capacity,
    single_stock_capacity,
    spread_cost,
)


pytestmark = pytest.mark.unit


def test_explicit_fee_sell_includes_stamp_tax_and_exchange_components() -> None:
    result = explicit_fee_components(
        notional=100_000,
        side="sell",
        commission_rate=0.0003,
        stamp_tax_rate=0.0005,
        transfer_rate=0.00001,
        exchange_rate=0.00002,
    )

    assert result["status"] == "ok"
    assert result["cost"] == pytest.approx(83.0)
    assert result["rate"] == pytest.approx(0.00083)
    assert result["components"] == pytest.approx(
        {
            "commission": 30.0,
            "stamp_tax": 50.0,
            "transfer": 1.0,
            "exchange": 2.0,
        }
    )


def test_explicit_fee_buy_does_not_apply_stamp_tax() -> None:
    result = explicit_fee_components(
        notional=100_000,
        side="buy",
        commission_rate=0.0003,
        stamp_tax_rate=None,
        transfer_rate=0.00001,
        exchange_rate=0.00002,
    )

    assert result["status"] == "ok"
    assert result["cost"] == pytest.approx(33.0)
    assert result["components"]["stamp_tax"] == 0.0


def test_spread_high_low_proxy_and_off_insufficient() -> None:
    result = spread_cost(notional=100_000, method="high_low_proxy", high=10.5, low=9.5, reference_price=10.0)

    assert result["status"] == "ok"
    assert result["estimated"] is True
    assert result["confidence"] == "low"
    assert result["rate"] == pytest.approx(0.05)
    assert result["cost"] == pytest.approx(5_000.0)

    off = spread_cost(notional=100_000, method="off")
    assert off["status"] == "insufficient"
    assert "spread_method_off" in off["reasons"]


def test_market_impact_and_participation_golden_values() -> None:
    participation = participation_rate(order_notional=1_000_000, adv_notional=100_000_000)
    impact = market_impact_cost(
        notional=1_000_000,
        adv_notional=100_000_000,
        sigma=0.02,
        impact_coefficient=0.5,
    )

    assert participation["status"] == "ok"
    assert participation["participation_rate"] == pytest.approx(0.01)
    assert impact["status"] == "ok"
    assert impact["coefficient_status"] == "research_prior"
    assert impact["participation_rate"] == pytest.approx(0.01)
    assert impact["rate"] == pytest.approx(0.001)
    assert impact["cost"] == pytest.approx(1_000.0)


def test_insufficient_inputs_are_reported_without_defaults() -> None:
    impact = market_impact_cost(notional=1_000_000, adv_notional=None, sigma=0.02, impact_coefficient=0.5)
    spread = spread_cost(notional=100_000, method="high_low_proxy", high=10.5, low=None, reference_price=10.0)
    capacity = portfolio_capacity(
        delta_weights=[0.05, 0.10],
        adv_notional=[100_000_000, None],
        participation_cap=0.10,
        symbols=["AAA", "BBB"],
    )

    assert impact["status"] == "insufficient"
    assert "invalid_adv_notional" in impact["reasons"]
    assert spread["status"] == "insufficient"
    assert "invalid_low" in spread["reasons"]
    assert capacity["status"] == "partial"
    assert capacity["insufficient"] == [{"symbol": "BBB", "reason": "invalid_adv_notional"}]


def test_capacity_single_portfolio_and_multi_day_amortization() -> None:
    single = single_stock_capacity(adv_notional=100_000_000, participation_cap=0.10)
    multi_day = single_stock_capacity(adv_notional=100_000_000, participation_cap=0.10, execution_days=3)
    portfolio = portfolio_capacity(
        delta_weights=[0.05, 0.10, 0.0],
        adv_notional=[100_000_000, 50_000_000, 1_000_000],
        participation_cap=0.10,
        symbols=["AAA", "BBB", "CCC"],
        quantile=0.5,
    )

    assert single["status"] == "ok"
    assert single["max_trade_notional"] == pytest.approx(10_000_000.0)
    assert multi_day["max_trade_notional"] == pytest.approx(30_000_000.0)
    assert portfolio["status"] == "ok"
    assert portfolio["capacity_min"] == pytest.approx(50_000_000.0)
    assert portfolio["capacity_quantile"] == pytest.approx(125_000_000.0)
    assert portfolio["bottleneck"]["symbol"] == "BBB"
    assert [row["symbol"] for row in portfolio["per_asset"]] == ["BBB", "AAA"]


def test_convex_weight_impact_cost_terms_use_power_three_halves() -> None:
    result = convex_impact_weight_cost_terms(
        delta_weights=[0.05, 0.10],
        adv_notional=[100_000_000, 50_000_000],
        sigma=[0.02, 0.03],
        aum=100_000_000,
        impact_coefficient=0.5,
    )

    assert result["status"] == "ok"
    assert result["power"] == 1.5
    assert result["coefficient_status"] == "research_prior"
    assert result["cost_rate_terms"][0] == pytest.approx(0.00011180339887498951)
    assert result["cost_terms"][0] == pytest.approx(11_180.339887498951)
    assert result["cost_rate_terms"][1] == pytest.approx(0.0006708203932499371)
    assert result["cost_terms"][1] == pytest.approx(67_082.03932499372)
    assert result["total_cost"] == pytest.approx(78_262.37921249267)
