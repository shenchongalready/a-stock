from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from src.quant.portfolio_optimizer.math import risk_decomposition


def single_period_attribution(
    *,
    holdings_weights: Sequence[float | None],
    benchmark_weights: Sequence[float | None],
    exposures: Sequence[Sequence[float | None]],
    factor_returns: Sequence[float | None],
    specific_returns: Sequence[float | None],
    realized_returns: Sequence[float | None],
    factor_names: Sequence[str] | None = None,
    asset_ids: Sequence[str] | None = None,
    factor_covariance: Sequence[Sequence[float]] | None = None,
    specific_variance: Sequence[float] | None = None,
    tolerance: float = 1e-9,
) -> dict[str, Any]:
    """Attribute one-period total and active return using consumed factor data."""
    prepared = _prepare(
        holdings_weights=holdings_weights,
        benchmark_weights=benchmark_weights,
        exposures=exposures,
        factor_returns=factor_returns,
        specific_returns=specific_returns,
        realized_returns=realized_returns,
        factor_names=factor_names,
        asset_ids=asset_ids,
    )
    w = prepared["holdings"]
    b = prepared["benchmark"]
    x = prepared["exposures"]
    f = prepared["factor_returns"]
    u = prepared["specific_returns"]
    realized = prepared["realized_returns"]
    names = prepared["factor_names"]
    active = w - b
    model_returns = x @ f + u
    asset_residual = realized - model_returns

    portfolio_exposure = x.T @ w
    benchmark_exposure = x.T @ b
    active_exposure = x.T @ active
    factor_total = portfolio_exposure * f
    factor_benchmark = benchmark_exposure * f
    factor_active = active_exposure * f
    specific_total = float(w @ u)
    specific_benchmark = float(b @ u)
    active_specific = float(active @ u)
    realized_total = float(w @ realized)
    realized_benchmark = float(b @ realized)
    realized_active = realized_total - realized_benchmark
    total_sum = float(np.sum(factor_total) + specific_total)
    active_sum = float(np.sum(factor_active) + active_specific)
    total_residual = float(w @ asset_residual)
    active_residual = float(active @ asset_residual)

    return {
        "status": "ok" if not prepared["missing"] else "partial",
        "factor_contributions": [
            {
                "factor": name,
                "total": float(total),
                "benchmark": float(benchmark),
                "active": float(active_value),
                "portfolio_exposure": float(pf_exp),
                "benchmark_exposure": float(bm_exp),
                "active_exposure": float(act_exp),
                "factor_return": float(ret),
            }
            for name, total, benchmark, active_value, pf_exp, bm_exp, act_exp, ret in zip(
                names,
                factor_total,
                factor_benchmark,
                factor_active,
                portfolio_exposure,
                benchmark_exposure,
                active_exposure,
                f,
                strict=True,
            )
        ],
        "specific": {
            "total": specific_total,
            "benchmark": specific_benchmark,
            "active": active_specific,
        },
        "returns": {
            "total": realized_total,
            "benchmark": realized_benchmark,
            "active": realized_active,
        },
        "residual": {
            "total": float(total_residual),
            "active": float(active_residual),
            "tolerance": float(tolerance),
            "total_within_tolerance": abs(total_residual) <= tolerance,
            "active_within_tolerance": abs(active_residual) <= tolerance,
        },
        "asset_residual": {asset: float(value) for asset, value in zip(prepared["asset_ids"], asset_residual, strict=True)},
        "reconciliation": {
            "total_contribution_sum": total_sum,
            "active_contribution_sum": active_sum,
            "total_return": realized_total,
            "active_return": realized_active,
        },
        "risk_decomposition": _risk(
            active,
            x,
            _filter_factor_covariance(factor_covariance, prepared["factor_mask"]),
            _filter_specific_variance(specific_variance, prepared["asset_mask"]),
            names,
        ),
        "coverage": {
            "input_assets": len(holdings_weights),
            "used_assets": int(w.size),
            "input_factors": len(factor_returns),
            "used_factors": int(f.size),
            "missing": prepared["missing"],
            "asset_ids": prepared["asset_ids"],
        },
    }


def _prepare(
    *,
    holdings_weights: Sequence[float | None],
    benchmark_weights: Sequence[float | None],
    exposures: Sequence[Sequence[float | None]],
    factor_returns: Sequence[float | None],
    specific_returns: Sequence[float | None],
    realized_returns: Sequence[float | None],
    factor_names: Sequence[str] | None,
    asset_ids: Sequence[str] | None,
) -> dict[str, Any]:
    holdings = _vector(holdings_weights, "holdings_weights")
    benchmark = _vector(benchmark_weights, "benchmark_weights")
    specific = _vector(specific_returns, "specific_returns")
    realized = _vector(realized_returns, "realized_returns")
    x_all = np.asarray(exposures, dtype=float)
    factors = _vector(factor_returns, "factor_returns")
    if x_all.ndim != 2:
        raise ValueError("exposures must be a two-dimensional matrix")
    if x_all.shape != (holdings.size, factors.size):
        raise ValueError("exposures shape must match assets x factors")
    if benchmark.size != holdings.size or specific.size != holdings.size or realized.size != holdings.size:
        raise ValueError("asset vectors must have matching length")
    names = list(factor_names) if factor_names is not None else [f"factor_{idx}" for idx in range(factors.size)]
    ids = list(asset_ids) if asset_ids is not None else [str(idx) for idx in range(holdings.size)]
    if len(names) != factors.size:
        raise ValueError("factor_names length must match factor_returns")
    if len(ids) != holdings.size:
        raise ValueError("asset_ids length must match holdings")

    factor_mask = np.isfinite(factors)
    asset_mask = np.isfinite(holdings) & np.isfinite(benchmark) & np.isfinite(specific) & np.isfinite(realized) & np.all(np.isfinite(x_all[:, factor_mask]), axis=1)
    if not np.any(factor_mask):
        raise ValueError("no complete factor returns")
    if not np.any(asset_mask):
        raise ValueError("no complete assets for attribution")
    missing = _missing(ids, names, asset_mask, factor_mask)
    return {
        "holdings": holdings[asset_mask],
        "benchmark": benchmark[asset_mask],
        "specific_returns": specific[asset_mask],
        "realized_returns": realized[asset_mask],
        "exposures": x_all[asset_mask][:, factor_mask],
        "factor_returns": factors[factor_mask],
        "factor_names": [name for name, keep in zip(names, factor_mask, strict=True) if keep],
        "asset_ids": [asset for asset, keep in zip(ids, asset_mask, strict=True) if keep],
        "asset_mask": asset_mask,
        "factor_mask": factor_mask,
        "missing": missing,
    }


def _risk(
    active_weights: np.ndarray,
    exposures: np.ndarray,
    factor_covariance: Sequence[Sequence[float]] | None,
    specific_variance: Sequence[float] | None,
    factor_names: Sequence[str],
) -> dict[str, Any] | None:
    if factor_covariance is None or specific_variance is None:
        return None
    return risk_decomposition(
        active_weights,
        exposures,
        factor_covariance,
        specific_variance,
        factor_names=factor_names,
    )


def _filter_factor_covariance(values: Sequence[Sequence[float]] | None, factor_mask: np.ndarray) -> list[list[float]] | None:
    if values is None:
        return None
    matrix = np.asarray(values, dtype=float)
    if matrix.ndim != 2 or matrix.shape != (factor_mask.size, factor_mask.size):
        raise ValueError("factor_covariance shape must match factor_returns length")
    return matrix[factor_mask][:, factor_mask].tolist()


def _filter_specific_variance(values: Sequence[float] | None, asset_mask: np.ndarray) -> list[float] | None:
    if values is None:
        return None
    vector = np.asarray(values, dtype=float)
    if vector.ndim != 1 or vector.size != asset_mask.size:
        raise ValueError("specific_variance length must match holdings")
    return vector[asset_mask].tolist()


def _missing(asset_ids: list[str], factor_names: list[str], asset_mask: np.ndarray, factor_mask: np.ndarray) -> dict[str, Any]:
    missing_assets = [asset for asset, keep in zip(asset_ids, asset_mask, strict=True) if not keep]
    missing_factors = [factor for factor, keep in zip(factor_names, factor_mask, strict=True) if not keep]
    out: dict[str, Any] = {}
    if missing_assets:
        out["assets"] = {"count": len(missing_assets), "samples": missing_assets[:5]}
    if missing_factors:
        out["factor_returns"] = {"count": len(missing_factors), "samples": missing_factors[:5]}
    return out


def _vector(values: Sequence[float | None], name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be a one-dimensional vector")
    return arr
