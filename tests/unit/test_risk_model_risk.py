from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pytest

from src.quant.risk_model.risk import covariance_frobenius_change, factor_covariance, specific_risk


pytestmark = pytest.mark.unit


def _factor_rows(days: int = 90) -> list[dict]:
    start = date(2026, 1, 1)
    rows: list[dict] = []
    for idx in range(days):
        trade_date = start + timedelta(days=idx)
        size = math.sin(idx / 5.0) * 0.008 + 0.0002 * idx / days
        value = math.cos(idx / 7.0) * 0.006 + 0.25 * size
        momentum = math.sin(idx / 11.0 + 0.5) * 0.005 - 0.15 * size
        rows.extend(
            [
                {"trade_date": trade_date, "factor": "size", "ret": size},
                {"trade_date": trade_date, "factor": "book_to_price", "ret": value},
                {"trade_date": trade_date, "factor": "momentum", "ret": momentum},
            ]
        )
    return rows


def test_rm4_factor_covariance_is_symmetric_psd_and_newey_west_changes_matrix() -> None:
    with_nw = factor_covariance(_factor_rows(), variance_halflife=12, correlation_halflife=30, newey_west_lags=3)
    without_nw = factor_covariance(_factor_rows(), variance_halflife=12, correlation_halflife=30, newey_west_lags=0)

    factors = with_nw["factors"]
    matrix = np.asarray([[with_nw["covariance"][i][j] for j in factors] for i in factors])
    eigenvalues = np.linalg.eigvalsh(matrix)

    assert with_nw["diagnostics"]["is_symmetric"] is True
    assert with_nw["diagnostics"]["is_psd"] is True
    assert float(np.min(eigenvalues)) >= -1e-12
    assert with_nw["diagnostics"]["newey_west_frobenius_norm"] > 0
    assert with_nw["covariance"] != without_nw["covariance"]


def test_rm4_factor_covariance_adjacent_frobenius_change_is_stable() -> None:
    earlier = factor_covariance(_factor_rows(80), variance_halflife=12, correlation_halflife=30, newey_west_lags=2)
    later = factor_covariance(_factor_rows(81), variance_halflife=12, correlation_halflife=30, newey_west_lags=2)

    change = covariance_frobenius_change(earlier, later)

    assert change is not None
    assert change < 0.00002


def test_factor_covariance_rejects_degenerate_short_complete_history() -> None:
    rows = [
        {"trade_date": date(2026, 1, 1), "factor": "country", "ret": 0.01},
        {"trade_date": date(2026, 1, 1), "factor": "style:size", "ret": -0.01},
        {"trade_date": date(2026, 1, 2), "factor": "country", "ret": -0.02},
        {"trade_date": date(2026, 1, 2), "factor": "style:size", "ret": 0.02},
    ]

    with pytest.raises(ValueError, match="not enough factor return history"):
        factor_covariance(rows)


def test_factor_covariance_rejects_tiny_diagonal_relative_to_cross_factor_scale() -> None:
    rows = []
    for idx in range(20):
        trade_date = date(2026, 1, 1) + timedelta(days=idx)
        rows.extend(
            [
                {"trade_date": trade_date, "factor": "country", "ret": math.sin(idx / 3.0) * 0.01},
                {"trade_date": trade_date, "factor": "style:size", "ret": math.cos(idx / 4.0) * 0.008},
                {"trade_date": trade_date, "factor": "style:flat", "ret": 0.000001 + idx * 1e-10},
            ]
        )

    with pytest.raises(ValueError, match="degenerate factor covariance forecast"):
        factor_covariance(rows, newey_west_lags=0)


def test_factor_covariance_rejects_block_relative_degenerate_factor() -> None:
    rows = []
    for idx in range(60):
        trade_date = date(2026, 1, 1) + timedelta(days=idx)
        rows.extend(
            [
                {"trade_date": trade_date, "factor": "country", "ret": math.sin(idx / 6.0) * 0.0006},
                {"trade_date": trade_date, "factor": "style:size", "ret": math.sin(idx / 3.0) * 0.010},
                {"trade_date": trade_date, "factor": "style:flat", "ret": math.cos(idx / 4.0) * 0.0001},
                {"trade_date": trade_date, "factor": "industry:bank", "ret": math.sin(idx / 5.0) * 0.012},
                {"trade_date": trade_date, "factor": "industry:tech", "ret": math.cos(idx / 7.0) * 0.011},
            ]
        )

    with pytest.raises(ValueError, match="block=style"):
        factor_covariance(rows, newey_west_lags=0)


def test_factor_covariance_does_not_reject_low_variance_country_against_global_median() -> None:
    rows = []
    for idx in range(60):
        trade_date = date(2026, 1, 1) + timedelta(days=idx)
        rows.extend(
            [
                {"trade_date": trade_date, "factor": "country", "ret": math.sin(idx / 6.0) * 0.0006},
                {"trade_date": trade_date, "factor": "style:size", "ret": math.sin(idx / 3.0) * 0.010},
                {"trade_date": trade_date, "factor": "style:value", "ret": math.cos(idx / 4.0) * 0.009},
                {"trade_date": trade_date, "factor": "industry:bank", "ret": math.sin(idx / 5.0) * 0.012},
                {"trade_date": trade_date, "factor": "industry:tech", "ret": math.cos(idx / 7.0) * 0.011},
            ]
        )

    result = factor_covariance(rows, newey_west_lags=0)

    assert result["diagnostics"]["factor_count"] == 5
    assert result["covariance"]["country"]["country"] > 1e-12


def test_factor_covariance_does_not_reject_low_variance_style_block_against_global_industry_median() -> None:
    rows = []
    for idx in range(60):
        trade_date = date(2026, 1, 1) + timedelta(days=idx)
        low = math.sin(idx / 5.0) * 0.00065
        rows.extend(
            [
                {"trade_date": trade_date, "factor": "country", "ret": math.cos(idx / 4.0) * 0.0007},
                {"trade_date": trade_date, "factor": "style:growth", "ret": low},
                {"trade_date": trade_date, "factor": "style:size", "ret": low * 1.05 + math.cos(idx / 9.0) * 0.00002},
                {"trade_date": trade_date, "factor": "style:value", "ret": low * 0.95 + math.sin(idx / 8.0) * 0.00002},
                {"trade_date": trade_date, "factor": "industry:bank", "ret": math.sin(idx / 3.0) * 0.012},
                {"trade_date": trade_date, "factor": "industry:tech", "ret": math.cos(idx / 4.0) * 0.011},
                {"trade_date": trade_date, "factor": "industry:energy", "ret": math.sin(idx / 6.0) * 0.010},
            ]
        )

    result = factor_covariance(rows, newey_west_lags=0)

    assert result["diagnostics"]["factor_count"] == 7
    assert result["covariance"]["style:growth"]["style:growth"] > 1e-12


def test_factor_covariance_rejects_matrix_scale_collapse() -> None:
    rows = []
    for idx in range(40):
        trade_date = date(2026, 1, 1) + timedelta(days=idx)
        rows.extend(
            [
                {"trade_date": trade_date, "factor": "country", "ret": math.sin(idx / 3.0) * 0.00001},
                {"trade_date": trade_date, "factor": "style:size", "ret": math.cos(idx / 4.0) * 0.000008},
                {"trade_date": trade_date, "factor": "style:value", "ret": math.sin(idx / 5.0) * 0.000006},
            ]
        )

    with pytest.raises(ValueError, match="median_diagonal"):
        factor_covariance(rows, newey_west_lags=0)


def test_rm4_specific_risk_shrinks_toward_industry_mean_and_marks_short_history() -> None:
    rows: list[dict] = []
    start = date(2026, 1, 1)
    specs = {
        "000001.SZ": ("801010.SI", 0.012),
        "000002.SZ": ("801010.SI", 0.004),
        "000003.SZ": ("801020.SI", 0.007),
        "000004.SZ": ("801010.SI", 0.010),
    }
    for code, (industry, scale) in specs.items():
        days = 8 if code != "000004.SZ" else 3
        for idx in range(days):
            rows.append(
                {
                    "trade_date": start + timedelta(days=idx),
                    "ts_code": code,
                    "industry_code": industry,
                    "specific_return": math.sin(idx + len(code)) * scale,
                }
            )

    result = specific_risk(rows, halflife=6, min_observations=5, shrinkage_weight=0.5)
    by_code = {row["ts_code"]: row for row in result["rows"]}

    high = by_code["000001.SZ"]
    low = by_code["000002.SZ"]
    short = by_code["000004.SZ"]

    assert high["raw_variance"] > high["shrink_target"]
    assert high["shrink_target"] < high["variance"] < high["raw_variance"]
    assert low["raw_variance"] < low["shrink_target"]
    assert low["raw_variance"] < low["variance"] < low["shrink_target"]
    assert short["status"] == "structural_estimate"
    assert short["missing"] is True
    assert short["missing_reasons"] == ["insufficient_history"]
    assert short["variance"] == pytest.approx(short["shrink_target"])


def test_rm4_risk_golden_snapshot() -> None:
    covariance = factor_covariance(_factor_rows(), variance_halflife=12, correlation_halflife=30, newey_west_lags=3)

    assert covariance["factors"] == ["book_to_price", "momentum", "size"]
    assert round(covariance["covariance"]["size"]["size"], 10) == 0.0001275988
    assert round(covariance["covariance"]["book_to_price"]["size"], 10) == 0.0000061763
    assert round(covariance["covariance"]["momentum"]["size"], 10) == -0.0000211678
    assert round(covariance["diagnostics"]["frobenius_norm"], 10) == 0.0001542754
