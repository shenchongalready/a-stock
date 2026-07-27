from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from src.quant.factors.base import Market, vwap
from src.quant.factors.zoo.qlib158.kmid import compute as compute_kmid
from src.services.event.signal_event_service import _format_amount, _impact_from_abs
from src.services.market.fund_flow_unified_service import normalize_tushare_moneyflow_row
from src.services.portfolio.portfolio_advisory_tca import attach_tca_estimate
from src.services.providers.eastmoney_research_service import (
    ResearchItem,
    _extract_metric_forecasts,
    build_research_pdf_consensus,
    parse_research_pdf_insights,
)
from src.utils.market_units import amount_to_yuan, moneyflow_to_yuan, vol_to_shares, vwap_from_amount_vol


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("amount", "vol", "expected"),
    [
        (108_000.0, 100_000.0, 10.8),
        (3_689_000.0, 100_000.0, 368.9),
        (12_576_000.0, 100_000.0, 1_257.6),
    ],
)
def test_tushare_vwap_three_stock_magnitudes(amount: float, vol: float, expected: float) -> None:
    assert amount_to_yuan(amount) == amount * 1000
    assert vol_to_shares(vol) == vol * 100
    assert vwap_from_amount_vol(amount, vol, market="equity_cn") == pytest.approx(expected)


def test_equity_cn_supplied_vwap_scale_is_validated_and_recomputed() -> None:
    amount = pd.DataFrame({"000001.SZ": [108_000.0, 110_000.0]})
    volume = pd.DataFrame({"000001.SZ": [100_000.0, 100_000.0]})
    wrong = pd.DataFrame({"000001.SZ": [1.08, 1.10]})

    corrected = vwap({"amount": amount, "volume": volume, "vwap": wrong}, Market.EQUITY_CN)

    assert corrected.iloc[:, 0].tolist() == pytest.approx([10.8, 11.0])


def test_equity_cn_qfq_vwap_validation_uses_adjustment_ratio() -> None:
    amount = pd.DataFrame({"000001.SZ": [7_100.0]})
    volume = pd.DataFrame({"000001.SZ": [1_000.0]})
    qfq_vwap = pd.DataFrame({"000001.SZ": [7.1]})
    ratio = pd.DataFrame({"000001.SZ": [0.1]})

    validated = vwap(
        {"amount": amount, "volume": volume, "vwap": qfq_vwap, "vwap_adjustment_ratio": ratio},
        Market.EQUITY_CN,
    )

    pd.testing.assert_frame_equal(validated, qfq_vwap)


def test_non_vwap_factor_is_unchanged_by_vwap_input() -> None:
    index = pd.date_range("2026-01-01", periods=3)
    panel = {
        "open": pd.DataFrame({"A": [10.0, 11.0, 12.0]}, index=index),
        "close": pd.DataFrame({"A": [11.0, 10.0, 12.5]}, index=index),
    }
    baseline = compute_kmid(panel)
    with_vwap = compute_kmid({**panel, "vwap": pd.DataFrame({"A": [1.0, 999.0, 2.0]}, index=index)})
    pd.testing.assert_frame_equal(baseline, with_vwap)


def test_tushare_moneyflow_normalizes_to_yuan_and_reclassifies() -> None:
    high = normalize_tushare_moneyflow_row("000001.SZ", {"trade_date": "20260717", "net_mf_amount": 10_000})
    medium = normalize_tushare_moneyflow_row("000002.SZ", {"trade_date": "20260717", "net_mf_amount": 2_000})
    low = normalize_tushare_moneyflow_row("000003.SZ", {"trade_date": "20260717", "net_mf_amount": 1_999.9})

    assert moneyflow_to_yuan(10_000) == 100_000_000
    assert [_impact_from_abs(item["main_net"], high_threshold=100_000_000, medium_threshold=20_000_000) for item in (high, medium, low)] == [
        "HIGH",
        "MEDIUM",
        "LOW",
    ]
    assert _format_amount(normalize_tushare_moneyflow_row("300308.SZ", {"net_mf_amount": 463_200})["main_net"]) == "46.32亿元"


def test_advisory_tca_missing_aum_is_visible_degradation() -> None:
    result = attach_tca_estimate(
        {
            "as_of": date(2026, 7, 17).isoformat(),
            "target_weights": [{"ts_code": "000001.SZ", "weight": 0.2, "previous_weight": 0.1}],
        }
    )

    assert result["degraded"] is True
    assert result["degrade_reasons"] == ["AUM 不可得"]
    assert result["tca_estimate"]["total_cost"] is None
    assert result["tca_estimate"]["reasons"] == ["AUM 不可得"]


def test_research_net_profit_forecasts_normalize_yi_and_wanyuan() -> None:
    records = _extract_metric_forecasts(
        "预计2026年归母净利润10亿元\n预计2027年归母净利润100000万元",
        metric="net_profit",
        metric_pattern=r"(?:归母净利润|净利润(?!率))",
    )

    assert [(record["year"], record["value"], record["unit"]) for record in records] == [
        (2026, 10.0, "亿元"),
        (2027, 10.0, "亿元"),
    ]


def test_research_consensus_does_not_average_yi_with_raw_wanyuan(monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        ResearchItem("A", "亿口径", "机构A", None, None, None, None, "000001.SZ", None, None, None, None, "u", None),
        ResearchItem("B", "万元口径", "机构B", None, None, None, None, "000001.SZ", None, None, None, None, "u", None),
    ]

    def fake_analyze(info_code: str, **_kwargs):
        text = "预计2026年归母净利润10亿元" if info_code == "A" else "预计2026年归母净利润100000万元"
        insights = parse_research_pdf_insights(text)
        return {"parser_available": True, "text_chars": len(text), "warnings": [], "insights": insights}

    monkeypatch.setattr("src.services.providers.eastmoney_research_service.analyze_research_pdf", fake_analyze)
    consensus = build_research_pdf_consensus(items, max_reports=2)["forecast_consensus"]["net_profit"][0]

    assert consensus["avg_value"] == 10.0
    assert consensus["count"] == 2
    assert consensus["unit"] == "亿元"
