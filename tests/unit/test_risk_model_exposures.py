from __future__ import annotations

import math

import pytest

from src.quant.risk_model.exposures import STYLE_FACTORS, build_style_exposures


pytestmark = pytest.mark.unit


def _history(seed: int, beta: float) -> tuple[list[float], list[float], list[float], list[float]]:
    market: list[float] = []
    excess: list[float] = []
    turnover: list[float] = []
    returns: list[float] = []
    for day in range(260):
        m = math.sin((day + 1) / 11.0) * 0.009 + ((day % 7) - 3) * 0.0007
        e = beta * m + math.cos((day + seed) / 9.0) * 0.003 + seed * 0.00003
        market.append(m)
        excess.append(e)
        returns.append(m + e)
        turnover.append(0.2 + seed * 0.03 + (day % 17) * 0.004)
    return market, excess, returns, turnover


def _panel() -> dict:
    rows = []
    for idx in range(8):
        code = f"00000{idx + 1}.SZ"
        mcap = 100.0 + idx * 55.0
        beta = 0.55 + idx * 0.12
        market, excess, returns, turnover = _history(idx + 1, beta)
        raw = {
            "total_mv": mcap,
            "circ_mv": mcap * 0.82,
            "pb": 0.8 + idx * 0.22,
            "pe_ttm": 7.0 + idx * 2.1,
            "turnover_rate": 0.8 + idx * 0.2,
            "n_cashflow_act": 5.0 + idx * 1.7,
            "ttm_n_cashflow_act": 5.0 + idx * 1.7,
            "total_liab": 35.0 + idx * 7.0,
            "total_assets": 90.0 + idx * 13.0,
            "total_hldr_eqy_inc_min_int": 55.0 + idx * 9.0,
            "revenue_growth": -0.03 + idx * 0.025,
            "earnings_growth": -0.05 + idx * 0.035,
            "eps_growth": -0.02 + idx * 0.03,
            "eps_forecast": None if idx == 0 else 0.4 + idx * 0.08,
            "return_history": returns,
            "market_return_history": market,
            "excess_return_history": excess,
            "turnover_history": turnover,
        }
        rows.append(
            {
                "ts_code": code,
                "as_of": "2026-06-16",
                "mcap": mcap,
                "industry_code": "801780.SI" if idx < 4 else "801030.SI",
                "raw_descriptors": raw,
                "close": 10.0 + idx,
                "in_universe": True,
            }
        )
    return {"as_of": "2026-06-16", "rows": rows}


def _weighted_mean(values: dict[str, float], weights: dict[str, float]) -> float:
    total = sum(weights[code] for code in values)
    return sum(values[code] * weights[code] for code in values) / total


def _dot(left: dict[str, float], right: dict[str, float], weights: dict[str, float]) -> float:
    codes = left.keys() & right.keys()
    total = sum(weights[code] for code in codes)
    return sum(left[code] * right[code] * weights[code] for code in codes) / total


def test_rm2_builds_all_cne5_style_exposures_with_standardization_and_orthogonalization() -> None:
    result = build_style_exposures(_panel())
    assert result["factors"] == list(STYLE_FACTORS)
    assert len(result["rows"]) == 8

    weights = {row["ts_code"]: row["mcap"] for row in result["rows"]}
    exposures = {
        factor: {row["ts_code"]: row["exposures"][factor] for row in result["rows"] if row["exposures"][factor] is not None}
        for factor in STYLE_FACTORS
    }
    for factor in STYLE_FACTORS:
        assert result["diagnostics"][factor]["coverage_count"] == 8
        assert result["diagnostics"][factor]["weighted_mean"] == pytest.approx(0.0, abs=1e-12)
        assert result["diagnostics"][factor]["std"] == pytest.approx(1.0, abs=1e-12)

    assert _dot(exposures["beta"], exposures["size"], weights) == pytest.approx(0.0, abs=1e-12)
    assert _dot(exposures["residual_volatility"], exposures["beta"], weights) == pytest.approx(0.0, abs=1e-12)
    assert _dot(exposures["residual_volatility"], exposures["size"], weights) == pytest.approx(0.0, abs=1e-12)
    assert _dot(exposures["nonlinear_size"], exposures["size"], weights) == pytest.approx(0.0, abs=1e-12)
    assert _dot(exposures["liquidity"], exposures["size"], weights) == pytest.approx(0.0, abs=1e-12)


def test_rm2_missing_descriptor_reweights_remaining_descriptors_without_default_fill() -> None:
    result = build_style_exposures(_panel())
    first = next(row for row in result["rows"] if row["ts_code"] == "000001.SZ")
    coverage = first["coverage"]["earnings_yield"]

    assert first["exposures"]["earnings_yield"] is not None
    assert coverage["reweighted"] is True
    assert "epfwd_forecast" in coverage["missing_descriptors"]
    assert coverage["available_weight"] == pytest.approx(0.8)
    assert coverage["ratio"] == pytest.approx(0.8)


def test_rm2_exposure_golden_snapshot() -> None:
    result = build_style_exposures(_panel())
    first = next(row for row in result["rows"] if row["ts_code"] == "000001.SZ")
    fourth = next(row for row in result["rows"] if row["ts_code"] == "000004.SZ")

    assert {key: round(first["exposures"][key], 6) for key in STYLE_FACTORS} == {
        "size": -2.318131,
        "beta": 2.282664,
        "momentum": -1.98281,
        "residual_volatility": 0.365823,
        "nonlinear_size": 1.396101,
        "book_to_price": 2.258412,
        "liquidity": 2.338123,
        "earnings_yield": 2.088474,
        "growth": -1.958366,
        "leverage": -2.337194,
    }
    assert {key: round(fourth["exposures"][key], 6) for key in ("size", "book_to_price", "growth", "leverage")} == {
        "size": -0.390797,
        "book_to_price": 0.337121,
        "growth": -0.649058,
        "leverage": -0.62847,
    }
