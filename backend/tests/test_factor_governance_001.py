from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from src.services.factor import factor_service


class _FixedDate(date):
    @classmethod
    def today(cls) -> date:
        return cls(2026, 6, 16)


def _quotes(*, start: float, step: float, days: int = 80, adjusted: bool = True) -> list[dict[str, Any]]:
    base = date(2026, 1, 1)
    rows: list[dict[str, Any]] = []
    for idx in range(days):
        close = round(start + step * idx, 4)
        rows.append(
            {
                "trade_date": (base + timedelta(days=idx)).isoformat(),
                "close": close,
                "close_adj": close * (1.01 if adjusted else 1.0),
            }
        )
    return rows


def _context(
    *,
    name: str,
    industry: str,
    daily: dict[str, Any],
    financial: dict[str, Any],
    incomes: list[dict[str, Any]],
    price_adjusted: bool,
    quote_start: float,
    quote_step: float,
    impacts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "basic": {"name": name, "industry": industry},
        "daily_basic": {"trade_date": "2026-03-20", **daily},
        "quotes": _quotes(start=quote_start, step=quote_step, adjusted=price_adjusted),
        "price_adjustment": {
            "adjusted": price_adjusted,
            "mode": "qfq" if price_adjusted else "raw",
            "adj_factor_samples": 80 if price_adjusted else 0,
            "missing_factor_count": 0 if price_adjusted else 80,
        },
        "financial": {"end_date": "2025-12-31", **financial},
        "incomes": incomes,
        "balances": [
            {
                "end_date": "2025-12-31",
                "total_hldr_eqy_inc_min_int": 1000,
                "total_assets": 1800,
                "total_liab": 800,
            }
        ],
        "cashflows": [
            {
                "end_date": "2025-12-31",
                "n_cashflow_act": 180,
                "free_cashflow": 120,
            }
        ],
        "recent_impacts": impacts or [],
    }


CONTEXTS: dict[str, dict[str, Any]] = {
    "000001.SZ": _context(
        name="稳健银行",
        industry="银行",
        daily={"pe_ttm": 6.5, "pb": 0.7, "ps_ttm": 1.2, "turnover_rate": 2.5, "volume_ratio": 1.1},
        financial={
            "roe": 13,
            "grossprofit_margin": 32,
            "netprofit_margin": 18,
            "ocfps": 2.2,
            "debt_to_assets": 78,
            "current_ratio": 1.2,
            "quick_ratio": 0.9,
        },
        incomes=[
            {"end_date": "2025-12-31", "total_revenue": 1200, "n_income_attr_p": 180},
            {"end_date": "2024-12-31", "total_revenue": 1100, "n_income_attr_p": 160},
        ],
        price_adjusted=True,
        quote_start=10,
        quote_step=0.03,
        impacts=[{"impact_direction": "POSITIVE", "final_confidence": 0.8}],
    ),
    "300750.SZ": _context(
        name="高增制造",
        industry="新能源",
        daily={"pe_ttm": 42, "pb": 6.2, "ps_ttm": 7.5, "turnover_rate": 9.5, "volume_ratio": 2.8},
        financial={
            "roe": 24,
            "grossprofit_margin": 44,
            "netprofit_margin": 19,
            "ocfps": 3.4,
            "debt_to_assets": 48,
            "current_ratio": 2.7,
            "quick_ratio": 1.8,
        },
        incomes=[
            {"end_date": "2025-12-31", "total_revenue": 2100, "n_income_attr_p": 260},
            {"end_date": "2024-12-31", "total_revenue": 1400, "n_income_attr_p": 160},
        ],
        price_adjusted=True,
        quote_start=60,
        quote_step=0.45,
        impacts=[{"impact_direction": "NEGATIVE", "final_confidence": 0.7}],
    ),
    "600519.SH": _context(
        name="高质消费",
        industry="食品饮料",
        daily={"pe_ttm": 28, "pb": 9.5, "ps_ttm": 11.0, "turnover_rate": 0.6, "volume_ratio": 0.65},
        financial={
            "roe": 31,
            "grossprofit_margin": 58,
            "netprofit_margin": 32,
            "ocfps": 4.5,
            "debt_to_assets": 18,
            "current_ratio": 4.0,
            "quick_ratio": 3.0,
        },
        incomes=[
            {"end_date": "2025-12-31", "total_revenue": 1800, "n_income_attr_p": 600},
            {"end_date": "2024-12-31", "total_revenue": 1650, "n_income_attr_p": 550},
        ],
        price_adjusted=False,
        quote_start=900,
        quote_step=-1.5,
    ),
}


LEGACY_PHASE1_LINEAR_ANCHORS = {
    "VALUATION_PE_TTM": (8.0, 80.0),
    "VALUATION_PB": (0.8, 8.0),
    "VALUATION_PS_TTM": (0.5, 10.0),
    "QUALITY_ROE": (25.0, 0.0),
    "QUALITY_GROSSPROFIT_MARGIN": (45.0, 5.0),
    "QUALITY_NETPROFIT_MARGIN": (20.0, -5.0),
    "QUALITY_OCFPS": (3.0, -1.0),
    "QUALITY_OCF_TO_PROFIT": (150.0, -20.0),
    "QUALITY_FREE_CASHFLOW_MARGIN": (15.0, -10.0),
    "GROWTH_REVENUE_YOY": (50.0, -20.0),
    "GROWTH_NET_PROFIT_YOY": (60.0, -30.0),
    "LEVERAGE_DEBT_TO_ASSETS": (20.0, 85.0),
    "LEVERAGE_CURRENT_RATIO": (3.0, 0.5),
    "LEVERAGE_QUICK_RATIO": (2.0, 0.3),
    "MOMENTUM_CLOSE_TO_MA20": (12.0, -12.0),
    "MOMENTUM_MA20_TO_MA60": (10.0, -10.0),
    "MOMENTUM_DRAWDOWN_60D": (0.0, -35.0),
}


EXPECTED_PHASE1_GOLDEN: dict[str, dict[str, Any]] = {
    "000001.SZ": {
        "composite_score": 71.28,
        "composite_direction": "POSITIVE",
        "factors": {
            "valuation": {"score": 97.54, "direction": "POSITIVE", "confidence": 0.7},
            "quality": {"score": 73.68, "direction": "POSITIVE", "confidence": 0.75},
            "growth": {"score": 44.39, "direction": "NEUTRAL", "confidence": 0.65},
            "leverage": {"score": 24.69, "direction": "NEGATIVE", "confidence": 0.7},
            "momentum": {"score": 87.19, "direction": "POSITIVE", "confidence": 0.8},
            "liquidity": {"score": 100.0, "direction": "POSITIVE", "confidence": 0.7},
            "event": {"score": 66.0, "direction": "POSITIVE", "confidence": 0.75},
            "dividend_adjustment": {"score": 65.0, "direction": "POSITIVE", "confidence": 0.35},
            "data_quality": {"score": 68.0, "direction": "POSITIVE", "confidence": 0.9},
        },
    },
    "300750.SZ": {
        "composite_score": 71.93,
        "composite_direction": "POSITIVE",
        "factors": {
            "valuation": {"score": 34.7, "direction": "NEGATIVE", "confidence": 0.7},
            "quality": {"score": 84.14, "direction": "POSITIVE", "confidence": 0.75},
            "growth": {"score": 100.0, "direction": "POSITIVE", "confidence": 0.65},
            "leverage": {"score": 77.72, "direction": "POSITIVE", "confidence": 0.7},
            "momentum": {"score": 87.64, "direction": "POSITIVE", "confidence": 0.8},
            "liquidity": {"score": 85.88, "direction": "POSITIVE", "confidence": 0.7},
            "event": {"score": 36.0, "direction": "NEUTRAL", "confidence": 0.75},
            "dividend_adjustment": {"score": 65.0, "direction": "POSITIVE", "confidence": 0.35},
            "data_quality": {"score": 68.0, "direction": "POSITIVE", "confidence": 0.9},
        },
    },
    "600519.SH": {
        "composite_score": 58.48,
        "composite_direction": "NEUTRAL",
        "factors": {
            "valuation": {"score": 24.07, "direction": "NEGATIVE", "confidence": 0.7},
            "quality": {"score": 82.68, "direction": "POSITIVE", "confidence": 0.75},
            "growth": {"score": 42.5, "direction": "NEUTRAL", "confidence": 0.65},
            "leverage": {"score": 100.0, "direction": "POSITIVE", "confidence": 0.7},
            "momentum": {"score": 57.18, "direction": "NEUTRAL", "confidence": 0.8},
            "liquidity": {"score": 70.62, "direction": "POSITIVE", "confidence": 0.7},
            "event": {"score": 50.0, "direction": "NEUTRAL", "confidence": 0.35},
            "dividend_adjustment": {"score": 45.0, "direction": "NEUTRAL", "confidence": 0.35},
            "data_quality": {"score": 68.0, "direction": "POSITIVE", "confidence": 0.9},
        },
    },
}


def _install_legacy_phase1_anchors(monkeypatch) -> None:
    for name, (best, worst) in LEGACY_PHASE1_LINEAR_ANCHORS.items():
        monkeypatch.setattr(factor_service.anchors, name, factor_service.anchors.LinearAnchor(best=best, worst=worst))
    monkeypatch.setattr(factor_service.anchors, "DIRECTION_POSITIVE_CUTOFF", 65.0)
    monkeypatch.setattr(factor_service.anchors, "DIRECTION_NEGATIVE_CUTOFF", 35.0)


def _install_context(monkeypatch) -> None:
    import src.services.event.event_factor_service as event_factor_service

    monkeypatch.setattr(factor_service, "date", _FixedDate)
    monkeypatch.setattr(
        factor_service,
        "compute_market_regime",
        lambda: {
            "dynamic_weights": factor_service.FACTOR_WEIGHTS,
            "latest_trade_date": "2026-03-20",
            "market_phase": "sideways",
            "market_label": "测试市场",
            "style_tilts": {},
            "adjustment_reasons": [],
        },
    )
    monkeypatch.setattr(factor_service, "_load_stock_context", lambda ts_code: CONTEXTS[ts_code])
    monkeypatch.setattr(event_factor_service, "event_factor_context_for_stock", lambda *args, **kwargs: {})


def _golden_projection(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "composite_score": snapshot["composite_score"],
        "composite_direction": snapshot["composite_direction"],
        "factors": {
            item["key"]: {
                "score": item["score"],
                "direction": item["direction"],
                "confidence": item["confidence"],
            }
            for item in snapshot["factors"]
        },
    }


def test_factor_governance_phase1_golden_scores_unchanged(monkeypatch) -> None:
    _install_context(monkeypatch)
    _install_legacy_phase1_anchors(monkeypatch)
    actual = {
        ts_code: _golden_projection(factor_service.compute_factor_snapshot(ts_code, persist=False))
        for ts_code in CONTEXTS
    }

    assert actual == EXPECTED_PHASE1_GOLDEN


def test_factor_governance_phase2_defaults_are_percentile_calibrated() -> None:
    assert factor_service.anchors.DIRECTION_POSITIVE_CUTOFF == 69.41715984845602
    assert factor_service.anchors.DIRECTION_NEGATIVE_CUTOFF == 39.17272183777941
    assert factor_service.anchors.VALUATION_PE_TTM.best == 14.43157
    assert factor_service.anchors.VALUATION_PE_TTM.worst == 229.39115
    assert factor_service.anchors.VALUATION_PE_TTM.best < factor_service.anchors.VALUATION_PE_TTM.worst
    assert factor_service.anchors.QUALITY_ROE.best == 15.4816
    assert factor_service.anchors.QUALITY_ROE.best > factor_service.anchors.QUALITY_ROE.worst
    assert factor_service.anchors.QUALITY_OCFPS.best == 1.77232
    assert factor_service.anchors.QUALITY_OCFPS.best > factor_service.anchors.QUALITY_OCFPS.worst
    assert factor_service.anchors.MOMENTUM_DRAWDOWN_60D.best == -8.781394
    assert factor_service.anchors.MOMENTUM_DRAWDOWN_60D.best > factor_service.anchors.MOMENTUM_DRAWDOWN_60D.worst


def test_factor_governance_financial_flows_require_canonical_ttm_not_linear_annualization() -> None:
    statement = factor_service._statement_metrics(
        {"end_date": "2026-03-31", "roe": 3.25, "ocfps": 0.55, "grossprofit_margin": 32, "netprofit_margin": 18},
        [{"end_date": "2026-03-31", "total_revenue": 1000, "n_income_attr_p": 80}],
        [{"end_date": "2026-03-31", "total_hldr_eqy_inc_min_int": 1000, "total_assets": 1800, "total_liab": 800}],
        [{"end_date": "2026-03-31", "n_cashflow_act": 120, "free_cashflow": 50}],
    )
    quality = statement["quality"]

    assert quality["period_basis"] == "ttm"
    assert quality["roe"] == 3.25
    assert quality["ocfps"] == 0.55
    assert quality["ocf_to_profit"] is None
    assert quality["grossprofit_margin"] == 32
    assert quality["netprofit_margin"] == 18
    assert factor_service._score_higher_better(
        quality["roe"],
        best=factor_service.anchors.QUALITY_ROE.best,
        worst=factor_service.anchors.QUALITY_ROE.worst,
    ) < 100
    assert factor_service._score_higher_better(
        13.0,
        best=factor_service.anchors.QUALITY_ROE.best,
        worst=factor_service.anchors.QUALITY_ROE.worst,
    ) < 100


def test_factor_governance_phase2_snapshot_shape_and_score_bounds(monkeypatch) -> None:
    _install_context(monkeypatch)
    snapshot = factor_service.compute_factor_snapshot("300750.SZ", persist=False)

    assert set(snapshot) >= {"composite_score", "composite_direction", "factors", "summary", "weights"}
    assert snapshot["composite_direction"] in {"POSITIVE", "NEUTRAL", "NEGATIVE", "UNKNOWN"}
    assert 0 <= snapshot["composite_score"] <= 100
    for item in snapshot["factors"]:
        if item["score"] is not None:
            assert 0 <= item["score"] <= 100
        assert set(item) >= {"key", "label", "category", "score", "direction", "confidence", "evidence"}


def test_factor_service_uses_externalized_anchor_names() -> None:
    source = factor_service.__loader__.get_source(factor_service.__name__)  # type: ignore[union-attr]
    assert "best=8" not in source
    assert "worst=80" not in source
    assert "score >= 65" not in source
    assert "score <= 35" not in source
    assert "anchors.VALUATION_PE_TTM" in source
    assert "anchors.DATA_QUALITY_STALE_DAYS" in source
