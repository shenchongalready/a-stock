from __future__ import annotations

from typing import Any

import numpy as np

from src.config import risk_model_config as cfg
from src.utils.coercion import to_float


def neutralize_signal_by_risk_exposures(
    rows: list[dict[str, Any]],
    *,
    signal_field: str = "signal",
    weight_field: str = "mcap",
    exposure_field: str = "exposures",
    factor_names: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Project a cross-sectional signal away from risk-model exposures.

    This is a pure N-1 kernel: it consumes a same-day signal vector and a
    same-day exposure matrix, uses cap-weighted least squares, and returns the
    residual signal. It intentionally does not consume any risk forecast layer.
    """
    factors = _factor_names(rows, exposure_field=exposure_field, factor_names=factor_names)
    prepared, skipped = _prepare_rows(
        rows,
        factors=factors,
        signal_field=signal_field,
        weight_field=weight_field,
        exposure_field=exposure_field,
    )
    if not factors:
        raise ValueError("no risk exposure factors supplied for neutralization")
    if len(prepared) <= len(factors):
        raise ValueError("not enough complete rows for risk exposure neutralization")

    x = np.asarray([row["x"] for row in prepared], dtype=float)
    y = np.asarray([row["signal"] for row in prepared], dtype=float)
    weights = np.asarray([row["weight"] for row in prepared], dtype=float)
    sqrt_weights = np.sqrt(weights)
    beta, _, rank, _ = np.linalg.lstsq(x * sqrt_weights[:, None], y * sqrt_weights, rcond=None)
    fitted = x @ beta
    residual = y - fitted

    result_rows: list[dict[str, Any]] = []
    for row, fitted_value, residual_value in zip(prepared, fitted, residual):
        result_rows.append(
            {
                "ts_code": row["ts_code"],
                "signal": row["signal"],
                "neutralized_signal": float(residual_value),
                "fitted_signal": float(fitted_value),
                "weight": row["weight"],
            }
        )

    diagnostics = _diagnostics(
        rows=prepared,
        factors=factors,
        x=x,
        y=y,
        fitted=fitted,
        residual=residual,
        weights=weights,
        beta=beta,
        rank=int(rank),
        skipped=skipped,
        n_input=len(rows),
    )
    return {
        "rows": result_rows,
        "diagnostics": diagnostics,
        "method": "cap-weighted risk exposure regression neutralization",
    }


def risk_model_neutralization_factor_names(
    *,
    industries: list[str] | tuple[str, ...],
    preset: str = "full",
    style_factors: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Resolve the configured neutralization factor set.

    Country and industry factors are always included. Presets only choose the
    style subset; callers may pass ``style_factors`` to override that subset.
    """
    normalized_preset = str(preset or "full").lower()
    if style_factors is not None:
        selected_styles = _validate_style_factors(style_factors)
        source = "custom"
    elif normalized_preset == "full":
        selected_styles = list(cfg.RISK_MODEL_NEUTRALIZATION_FULL_STYLE_FACTORS)
        source = "full"
    elif normalized_preset == "risk":
        selected_styles = list(cfg.RISK_MODEL_NEUTRALIZATION_RISK_STYLE_FACTORS)
        source = "risk"
    else:
        raise ValueError(f"unsupported neutralization preset: {preset}")
    industry_factors = [f"industry:{industry}" for industry in industries]
    selected_style_factors = [f"style:{factor}" for factor in selected_styles]
    retained_styles = [factor for factor in cfg.RISK_MODEL_CNE5_STYLE_FACTORS if factor not in set(selected_styles)]
    return {
        "preset": source,
        "style_factors": selected_styles,
        "retained_style_factors": retained_styles,
        "factor_names": ["country"] + industry_factors + selected_style_factors,
        "always_included": ["country", "industry"],
    }


def _validate_style_factors(style_factors: list[str] | tuple[str, ...]) -> list[str]:
    allowed = set(cfg.RISK_MODEL_CNE5_STYLE_FACTORS)
    values = [str(factor).replace("style:", "") for factor in style_factors]
    invalid = [factor for factor in values if factor not in allowed]
    if invalid:
        raise ValueError(f"unsupported neutralization style factors: {', '.join(invalid)}")
    return list(dict.fromkeys(values))


def _factor_names(
    rows: list[dict[str, Any]],
    *,
    exposure_field: str,
    factor_names: list[str] | tuple[str, ...] | None,
) -> list[str]:
    if factor_names is not None:
        return [str(factor) for factor in factor_names]
    factors: set[str] = set()
    for row in rows:
        exposures = _exposures(row, exposure_field=exposure_field)
        factors.update(str(factor) for factor in exposures)
    return sorted(factors)


def _prepare_rows(
    rows: list[dict[str, Any]],
    *,
    factors: list[str],
    signal_field: str,
    weight_field: str,
    exposure_field: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    skipped = {"missing_signal": 0, "missing_weight": 0, "missing_exposure": 0}
    prepared: list[dict[str, Any]] = []
    for row in rows:
        signal = to_float(row.get(signal_field))
        if signal is None:
            skipped["missing_signal"] += 1
            continue
        weight = to_float(row.get(weight_field) or row.get("total_mv"))
        if weight is None or weight <= 0:
            skipped["missing_weight"] += 1
            continue
        exposures = _exposures(row, exposure_field=exposure_field)
        values = [to_float(exposures.get(factor)) for factor in factors]
        if any(value is None for value in values):
            skipped["missing_exposure"] += 1
            continue
        prepared.append(
            {
                "ts_code": str(row.get("ts_code") or ""),
                "signal": float(signal),
                "weight": float(weight),
                "x": [float(value) for value in values if value is not None],
            }
        )
    return prepared, skipped


def _exposures(row: dict[str, Any], *, exposure_field: str) -> dict[str, Any]:
    raw = row.get(exposure_field)
    if isinstance(raw, dict):
        return raw
    return row


def _diagnostics(
    *,
    rows: list[dict[str, Any]],
    factors: list[str],
    x: np.ndarray,
    y: np.ndarray,
    fitted: np.ndarray,
    residual: np.ndarray,
    weights: np.ndarray,
    beta: np.ndarray,
    rank: int,
    skipped: dict[str, int],
    n_input: int,
) -> dict[str, Any]:
    weighted_mean = float(np.average(y, weights=weights))
    sst = float(np.sum(weights * (y - weighted_mean) ** 2))
    sse = float(np.sum(weights * residual**2))
    weight_total = float(np.sum(weights))
    residual_exposure = {
        factor: float(np.sum(weights * residual * x[:, idx]) / weight_total)
        for idx, factor in enumerate(factors)
    }
    return {
        "n_input": n_input,
        "n_used": len(rows),
        "n_skipped": sum(skipped.values()),
        "skipped": skipped,
        "factor_names": factors,
        "factor_count": len(factors),
        "rank": rank,
        "weighted_r2": _r2(sse, sst),
        "factor_r2": _factor_r2(x=x, y=y, weights=weights, factors=factors),
        "beta": {factor: float(value) for factor, value in zip(factors, beta)},
        "residual_weighted_mean": float(np.average(residual, weights=weights)),
        "residual_factor_exposure": residual_exposure,
        "weight_method": "market_cap",
        "pit_alignment": "same-day signal neutralized by same-day risk exposures",
    }


def _factor_r2(*, x: np.ndarray, y: np.ndarray, weights: np.ndarray, factors: list[str]) -> dict[str, float | None]:
    values: dict[str, float | None] = {}
    for idx, factor in enumerate(factors):
        column = x[:, idx]
        if float(np.max(column) - np.min(column)) <= 1e-15:
            values[factor] = None
            continue
        design = np.column_stack([np.ones_like(column), column])
        sqrt_weights = np.sqrt(weights)
        beta, _, _, _ = np.linalg.lstsq(design * sqrt_weights[:, None], y * sqrt_weights, rcond=None)
        fitted = design @ beta
        weighted_mean = float(np.average(y, weights=weights))
        sst = float(np.sum(weights * (y - weighted_mean) ** 2))
        sse = float(np.sum(weights * (y - fitted) ** 2))
        values[factor] = _r2(sse, sst)
    return values


def _r2(sse: float, sst: float) -> float | None:
    if sst <= 0:
        return 1.0 if sse <= 1e-18 else None
    return float(1.0 - sse / sst)
