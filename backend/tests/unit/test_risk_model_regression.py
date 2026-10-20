from __future__ import annotations

import pytest

from src.quant.risk_model.regression import align_lagged_exposure_returns, cross_section_factor_returns


pytestmark = pytest.mark.unit


def _regression_rows() -> list[dict]:
    specs = [
        ("000001.SZ", "801010.SI", 100.0, -1.2, 0.8, 0.0004),
        ("000002.SZ", "801010.SI", 200.0, -0.7, -0.4, -0.0002),
        ("000003.SZ", "801010.SI", 300.0, 0.2, 1.1, 0.0003),
        ("000004.SZ", "801010.SI", 400.0, 0.9, -0.6, -0.0005),
        ("000005.SZ", "801020.SI", 150.0, -1.0, -0.7, 0.0002),
        ("000006.SZ", "801020.SI", 250.0, -0.1, 0.5, -0.0004),
        ("000007.SZ", "801020.SI", 250.0, 0.6, -1.0, 0.0005),
        ("000008.SZ", "801020.SI", 350.0, 1.3, 0.3, -0.0003),
    ]
    country = 0.006
    industry = {"801010.SI": 0.014, "801020.SI": -0.014}
    size_ret = 0.024
    beta_ret = -0.011
    rows = []
    for code, industry_code, mcap, size, beta, noise in specs:
        ret = country + industry[industry_code] + size_ret * size + beta_ret * beta + noise
        rows.append(
            {
                "ts_code": code,
                "industry_code": industry_code,
                "mcap": mcap,
                "excess_ret": ret,
                "exposures": {"size": size, "beta": beta},
                "exposure_as_of": "2026-06-15",
                "return_as_of": "2026-06-16",
            }
        )
    return rows


def test_rm3_cross_section_wls_solves_factor_returns_and_zero_sum_industries() -> None:
    result = cross_section_factor_returns(_regression_rows(), style_factors=("size", "beta"))

    factor_returns = result["factor_returns"]
    industries = factor_returns["industries"]
    styles = factor_returns["styles"]
    diagnostics = result["diagnostics"]

    assert factor_returns["country"] == pytest.approx(0.006, abs=7e-4)
    assert industries["801010.SI"] == pytest.approx(0.014, abs=7e-4)
    assert industries["801020.SI"] == pytest.approx(-0.014, abs=7e-4)
    assert styles["size"] == pytest.approx(0.024, abs=7e-4)
    assert styles["beta"] == pytest.approx(-0.011, abs=7e-4)
    assert diagnostics["industry_weighted_sum"] == pytest.approx(0.0, abs=1e-12)
    assert diagnostics["specific_return_weighted_mean"] == pytest.approx(0.0, abs=1e-12)
    assert diagnostics["weighted_r2"] is not None and diagnostics["weighted_r2"] > 0.999
    assert diagnostics["condition_number"] is not None
    assert "style:size" in diagnostics["t_stats"]


def test_rm3_lag_alignment_uses_t_minus_1_exposures_not_same_day() -> None:
    exposure_t_minus_1 = {
        "as_of": "2026-06-15",
        "rows": [
            {"ts_code": "000001.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": -1.0}},
            {"ts_code": "000002.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": -0.3}},
            {"ts_code": "000003.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": 0.4}},
            {"ts_code": "000004.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": 1.1}},
        ],
    }
    exposure_t = {
        "as_of": "2026-06-16",
        "rows": [
            {"ts_code": "000001.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": 1.0}},
            {"ts_code": "000002.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": 0.3}},
            {"ts_code": "000003.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": -0.4}},
            {"ts_code": "000004.SZ", "industry_code": "801010.SI", "mcap": 100.0, "exposures": {"size": -1.1}},
        ],
    }
    returns_t = {
        "as_of": "2026-06-16",
        "rows": [
            {"ts_code": row["ts_code"], "excess_ret": row["exposures"]["size"] * 0.04}
            for row in exposure_t_minus_1["rows"]
        ],
    }

    aligned = align_lagged_exposure_returns([exposure_t_minus_1, exposure_t], [returns_t])
    result = cross_section_factor_returns(aligned, style_factors=("size",))

    assert {row["exposure_as_of"] for row in aligned} == {"2026-06-15"}
    assert {row["return_as_of"] for row in aligned} == {"2026-06-16"}
    assert result["factor_returns"]["styles"]["size"] == pytest.approx(0.04, abs=1e-12)

    same_day_rows = align_lagged_exposure_returns([exposure_t], [returns_t])
    assert same_day_rows == []


def test_rm3_regression_golden_snapshot() -> None:
    result = cross_section_factor_returns(_regression_rows(), style_factors=("size", "beta"))

    assert round(result["factor_returns"]["country"], 6) == 0.005986
    assert {key: round(value, 6) for key, value in result["factor_returns"]["industries"].items()} == {
        "801010.SI": 0.013951,
        "801020.SI": -0.013951,
    }
    assert {key: round(value, 6) for key, value in result["factor_returns"]["styles"].items()} == {
        "size": 0.023821,
        "beta": -0.01098,
    }
    assert round(result["diagnostics"]["weighted_r2"], 6) == 0.999774
