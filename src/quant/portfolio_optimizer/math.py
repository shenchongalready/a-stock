from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np


def portfolio_factor_exposure(weights: Sequence[float], exposures: Sequence[Sequence[float]]) -> np.ndarray:
    """Return X^T w using asset-by-factor exposures."""
    w, x, _, _ = _aligned_inputs(weights, exposures, None, None)
    return x.T @ w


def portfolio_variance(
    weights: Sequence[float],
    exposures: Sequence[Sequence[float]],
    factor_covariance: Sequence[Sequence[float]],
    specific_variance: Sequence[float],
) -> float:
    """Compute w^T Sigma w via X F X^T + Delta without building Sigma."""
    w, x, f, delta = _aligned_inputs(weights, exposures, factor_covariance, specific_variance)
    factor_exposure = x.T @ w
    factor_var = float(factor_exposure.T @ f @ factor_exposure)
    specific_var = float(np.sum((w * w) * delta))
    return max(factor_var + specific_var, 0.0)


def tracking_error(
    weights: Sequence[float],
    benchmark_weights: Sequence[float],
    exposures: Sequence[Sequence[float]],
    factor_covariance: Sequence[Sequence[float]],
    specific_variance: Sequence[float],
) -> float:
    """Return sqrt((w-b)^T Sigma (w-b)) using factor decomposition."""
    active = _vector(weights, "weights") - _vector(benchmark_weights, "benchmark_weights")
    return math.sqrt(portfolio_variance(active, exposures, factor_covariance, specific_variance))


def expected_return(alpha: Sequence[float], weights: Sequence[float]) -> float:
    """Return alpha^T w."""
    return float(_vector(alpha, "alpha") @ _vector(weights, "weights"))


def turnover(weights: Sequence[float], previous_weights: Sequence[float]) -> float:
    """Return sum(|w-w_prev|)."""
    return float(np.sum(np.abs(_vector(weights, "weights") - _vector(previous_weights, "previous_weights"))))


def risk_decomposition(
    weights: Sequence[float],
    exposures: Sequence[Sequence[float]],
    factor_covariance: Sequence[Sequence[float]],
    specific_variance: Sequence[float],
    *,
    factor_names: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Decompose variance into factor and specific components."""
    w, x, f, delta = _aligned_inputs(weights, exposures, factor_covariance, specific_variance)
    names = list(factor_names) if factor_names is not None else [f"factor_{idx}" for idx in range(f.shape[0])]
    if len(names) != f.shape[0]:
        raise ValueError("factor_names length must match factor_covariance dimension")
    factor_exposure = x.T @ w
    marginal = f @ factor_exposure
    factor_contrib = factor_exposure * marginal
    specific_contrib = (w * w) * delta
    factor_var = float(np.sum(factor_contrib))
    specific_var = float(np.sum(specific_contrib))
    total_var = max(factor_var + specific_var, 0.0)
    return {
        "total_variance": total_var,
        "factor_variance": factor_var,
        "specific_variance": specific_var,
        "factor_variance_pct": _ratio(factor_var, total_var),
        "specific_variance_pct": _ratio(specific_var, total_var),
        "factor_exposure": {name: float(value) for name, value in zip(names, factor_exposure, strict=True)},
        "factors": [
            {
                "factor": name,
                "exposure": float(exposure),
                "marginal_contribution": float(marginal_value),
                "variance_contribution": float(contribution),
                "variance_pct": _ratio(float(contribution), total_var),
            }
            for name, exposure, marginal_value, contribution in zip(names, factor_exposure, marginal, factor_contrib, strict=True)
        ],
        "specific_contributions": [float(value) for value in specific_contrib],
    }


def _aligned_inputs(
    weights: Sequence[float],
    exposures: Sequence[Sequence[float]],
    factor_covariance: Sequence[Sequence[float]] | None,
    specific_variance: Sequence[float] | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    w = _vector(weights, "weights")
    x = _matrix(exposures, "exposures")
    if x.shape[0] != w.shape[0]:
        raise ValueError("exposures row count must match weights length")
    f = np.zeros((x.shape[1], x.shape[1]), dtype=float) if factor_covariance is None else _matrix(factor_covariance, "factor_covariance")
    if f.shape != (x.shape[1], x.shape[1]):
        raise ValueError("factor_covariance shape must match exposure factor count")
    delta = np.zeros(w.shape[0], dtype=float) if specific_variance is None else _vector(specific_variance, "specific_variance")
    if delta.shape[0] != w.shape[0]:
        raise ValueError("specific_variance length must match weights length")
    if np.any(delta < 0):
        raise ValueError("specific_variance must be non-negative")
    return w, x, f, delta


def _vector(values: Sequence[float], name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be a one-dimensional vector")
    return arr


def _matrix(values: Sequence[Sequence[float]], name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 2:
        raise ValueError(f"{name} must be a two-dimensional matrix")
    return arr


def _ratio(value: float, total: float) -> float | None:
    return None if total <= 0 else float(value / total)
