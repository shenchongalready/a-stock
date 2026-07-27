from __future__ import annotations

import numpy as np
import pytest

from src.quant.portfolio_optimizer import (
    expected_return,
    portfolio_factor_exposure,
    portfolio_variance,
    risk_decomposition,
    tracking_error,
    turnover,
)


pytestmark = pytest.mark.unit


def _sample_inputs() -> dict[str, np.ndarray]:
    return {
        "w": np.asarray([0.40, 0.35, 0.25]),
        "b": np.asarray([0.30, 0.40, 0.30]),
        "w_prev": np.asarray([0.45, 0.30, 0.25]),
        "alpha": np.asarray([0.08, 0.04, -0.01]),
        "x": np.asarray(
            [
                [1.0, 0.2],
                [0.4, 1.1],
                [-0.3, 0.7],
            ]
        ),
        "f": np.asarray(
            [
                [0.040, 0.006],
                [0.006, 0.090],
            ]
        ),
        "delta": np.asarray([0.010, 0.020, 0.015]),
    }


def test_portfolio_math_golden_values() -> None:
    data = _sample_inputs()

    exposure = portfolio_factor_exposure(data["w"], data["x"])
    variance = portfolio_variance(data["w"], data["x"], data["f"], data["delta"])
    te = tracking_error(data["w"], data["b"], data["x"], data["f"], data["delta"])
    ret = expected_return(data["alpha"], data["w"])
    traded = turnover(data["w"], data["w_prev"])

    assert exposure.tolist() == pytest.approx([0.465, 0.64])
    assert variance == pytest.approx(0.0540717)
    assert te == pytest.approx(0.03016123339653073)
    assert ret == pytest.approx(0.0435)
    assert traded == pytest.approx(0.10)


def test_factor_decomposition_variance_matches_dense_covariance() -> None:
    data = _sample_inputs()
    dense_sigma = data["x"] @ data["f"] @ data["x"].T + np.diag(data["delta"])

    decomposed = portfolio_variance(data["w"], data["x"], data["f"], data["delta"])
    dense = float(data["w"].T @ dense_sigma @ data["w"])

    assert decomposed == pytest.approx(dense, abs=1e-12)


def test_tracking_error_matches_dense_active_variance() -> None:
    data = _sample_inputs()
    dense_sigma = data["x"] @ data["f"] @ data["x"].T + np.diag(data["delta"])
    active = data["w"] - data["b"]

    decomposed = tracking_error(data["w"], data["b"], data["x"], data["f"], data["delta"])
    dense = float(np.sqrt(active.T @ dense_sigma @ active))

    assert decomposed == pytest.approx(dense, abs=1e-12)


def test_risk_decomposition_factor_specific_and_contributions() -> None:
    data = _sample_inputs()

    result = risk_decomposition(data["w"], data["x"], data["f"], data["delta"], factor_names=("size", "value"))

    assert result["total_variance"] == pytest.approx(0.0540717)
    assert result["factor_variance"] == pytest.approx(0.0490842)
    assert result["specific_variance"] == pytest.approx(0.0049875)
    assert result["factor_variance_pct"] == pytest.approx(0.9077613613036024)
    assert result["specific_variance_pct"] == pytest.approx(0.09223863869639756)
    assert result["factor_exposure"] == pytest.approx({"size": 0.465, "value": 0.64})
    assert result["factors"][0]["factor"] == "size"
    assert result["factors"][0]["exposure"] == pytest.approx(0.465)
    assert result["factors"][0]["marginal_contribution"] == pytest.approx(0.02244)
    assert result["factors"][0]["variance_contribution"] == pytest.approx(0.0104346)
    assert result["factors"][0]["variance_pct"] == pytest.approx(0.19297710262484813)
    assert result["factors"][1]["factor"] == "value"
    assert result["factors"][1]["exposure"] == pytest.approx(0.64)
    assert result["factors"][1]["marginal_contribution"] == pytest.approx(0.06039)
    assert result["factors"][1]["variance_contribution"] == pytest.approx(0.0386496)
    assert result["factors"][1]["variance_pct"] == pytest.approx(0.7147842586787543)
    assert sum(item["variance_contribution"] for item in result["factors"]) == pytest.approx(result["factor_variance"])
    assert sum(result["specific_contributions"]) == pytest.approx(result["specific_variance"])


def test_portfolio_math_rejects_inconsistent_shapes() -> None:
    data = _sample_inputs()

    with pytest.raises(ValueError, match="exposures row count"):
        portfolio_variance([0.5, 0.5], data["x"], data["f"], data["delta"])
    with pytest.raises(ValueError, match="factor_covariance shape"):
        portfolio_variance(data["w"], data["x"], np.eye(3), data["delta"])
    with pytest.raises(ValueError, match="specific_variance must be non-negative"):
        portfolio_variance(data["w"], data["x"], data["f"], [-0.1, 0.2, 0.3])
