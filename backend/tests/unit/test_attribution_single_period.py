from __future__ import annotations

import pytest

from src.quant.attribution import single_period_attribution


pytestmark = pytest.mark.unit


def _sample() -> dict[str, object]:
    return {
        "holdings_weights": [0.5, 0.3, 0.2],
        "benchmark_weights": [0.4, 0.4, 0.2],
        "exposures": [[1.0, 0.2], [0.5, 1.0], [-0.2, 0.3]],
        "factor_returns": [0.02, -0.01],
        "specific_returns": [0.005, -0.002, 0.001],
        "realized_returns": [0.023, -0.002, -0.006],
        "factor_names": ["style:size", "style:value"],
        "asset_ids": ["000001.SZ", "000002.SZ", "000003.SZ"],
        "factor_covariance": [[0.04, 0.01], [0.01, 0.09]],
        "specific_variance": [0.02, 0.03, 0.04],
    }


def test_attr1_single_period_golden_reconciles_active_return() -> None:
    result = single_period_attribution(**_sample())

    assert result["status"] == "ok"
    assert result["returns"] == pytest.approx({"total": 0.0097, "benchmark": 0.0072, "active": 0.0025})
    assert result["specific"] == pytest.approx({"total": 0.0021, "benchmark": 0.0014, "active": 0.0007})
    size, value = result["factor_contributions"]
    assert size["factor"] == "style:size"
    assert value["factor"] == "style:value"
    assert {key: size[key] for key in size if key != "factor"} == pytest.approx(
        {
            "total": 0.0122,
            "benchmark": 0.0112,
            "active": 0.001,
            "portfolio_exposure": 0.61,
            "benchmark_exposure": 0.56,
            "active_exposure": 0.05,
            "factor_return": 0.02,
        }
    )
    assert {key: value[key] for key in value if key != "factor"} == pytest.approx(
        {
            "total": -0.0046,
            "benchmark": -0.0054,
            "active": 0.0008,
            "portfolio_exposure": 0.46,
            "benchmark_exposure": 0.54,
            "active_exposure": -0.08,
            "factor_return": -0.01,
        }
    )
    assert result["reconciliation"]["total_contribution_sum"] == pytest.approx(result["returns"]["total"])
    assert result["reconciliation"]["active_contribution_sum"] == pytest.approx(result["returns"]["active"])
    assert abs(result["residual"]["total"]) <= 1e-12
    assert abs(result["residual"]["active"]) <= 1e-12
    assert result["residual"]["total_within_tolerance"] is True
    assert result["residual"]["active_within_tolerance"] is True
    assert result["asset_residual"] == pytest.approx({"000001.SZ": 0.0, "000002.SZ": 0.0, "000003.SZ": 0.0})


def test_attr1_mismatched_realized_returns_produce_nonzero_residual() -> None:
    data = _sample()
    data["realized_returns"] = [0.033, -0.002, -0.006]

    result = single_period_attribution(**data)

    assert result["asset_residual"] == pytest.approx({"000001.SZ": 0.01, "000002.SZ": 0.0, "000003.SZ": 0.0})
    assert result["residual"]["total"] == pytest.approx(0.005)
    assert result["residual"]["active"] == pytest.approx(0.001)
    assert result["reconciliation"]["total_return"] == pytest.approx(result["reconciliation"]["total_contribution_sum"] + 0.005)
    assert result["reconciliation"]["active_return"] == pytest.approx(result["reconciliation"]["active_contribution_sum"] + 0.001)
    assert result["residual"]["total_within_tolerance"] is False
    assert result["residual"]["active_within_tolerance"] is False


def test_attr1_risk_decomposition_uses_active_weights() -> None:
    result = single_period_attribution(**_sample())
    risk = result["risk_decomposition"]

    assert risk["factor_exposure"] == pytest.approx({"style:size": 0.05, "style:value": -0.08})
    assert risk["factor_variance"] == pytest.approx(0.000596)
    assert risk["specific_variance"] == pytest.approx(0.0005)
    assert risk["total_variance"] == pytest.approx(0.001096)


def test_attr1_total_is_active_special_case_when_benchmark_is_zero() -> None:
    data = _sample()
    data["benchmark_weights"] = [0.0, 0.0, 0.0]

    result = single_period_attribution(**data)

    assert result["returns"]["active"] == pytest.approx(result["returns"]["total"])
    assert result["specific"]["active"] == pytest.approx(result["specific"]["total"])
    for item in result["factor_contributions"]:
        assert item["active"] == pytest.approx(item["total"])


def test_attr1_missing_inputs_are_excluded_and_reported() -> None:
    data = _sample()
    data["specific_returns"] = [0.005, None, 0.001]
    data["realized_returns"] = [0.023, -0.002, None]
    data["factor_returns"] = [0.02, None]
    data.pop("factor_covariance")
    data.pop("specific_variance")

    result = single_period_attribution(**data)

    assert result["status"] == "partial"
    assert result["coverage"]["used_assets"] == 1
    assert result["coverage"]["used_factors"] == 1
    assert result["coverage"]["missing"]["assets"] == {"count": 2, "samples": ["000002.SZ", "000003.SZ"]}
    assert result["coverage"]["missing"]["factor_returns"] == {"count": 1, "samples": ["style:value"]}
    assert result["risk_decomposition"] is None
