from __future__ import annotations

from datetime import date
from typing import Any, Mapping

import numpy as np

from src.config import risk_model_config as cfg
from src.quant.risk_model.exposures import STYLE_FACTORS
from src.utils.coercion import to_float


ORTHOGONALITY_PAIRS: tuple[tuple[str, str], ...] = (
    ("beta", "size"),
    ("residual_volatility", "beta"),
    ("residual_volatility", "size"),
    ("nonlinear_size", "size"),
    ("liquidity", "size"),
)


def style_exposure_orthogonality_report(
    exposure_rows_by_date: Mapping[date, list[Mapping[str, Any]]],
    context_by_date_code: Mapping[tuple[date, str], Mapping[str, Any]],
    *,
    threshold_abs: float = cfg.RISK_MODEL_ORTHOGONALITY_CORRELATION_ABS_THRESHOLD,
    factors: tuple[str, ...] = STYLE_FACTORS,
) -> dict[str, Any]:
    """Validate CNE5 orthogonalized style exposures with cap-weighted correlation."""
    context_by_date = _context_by_date(context_by_date_code)
    cap_by_date: dict[date, dict[str, dict[str, float | None]]] = {}
    equal_by_date: dict[date, dict[str, dict[str, float | None]]] = {}
    for trade_date in sorted(exposure_rows_by_date):
        exposures = _exposures_by_code(exposure_rows_by_date[trade_date], factors=factors)
        weights = _weights_for_date(context_by_date.get(trade_date, {}))
        cap_matrix = _correlation_matrix(exposures, factors=factors, weights=weights)
        equal_matrix = _correlation_matrix(exposures, factors=factors, weights=None, eligible_codes=set(weights))
        if cap_matrix:
            cap_by_date[trade_date] = cap_matrix
            equal_by_date[trade_date] = equal_matrix

    latest_date = max(cap_by_date) if cap_by_date else None
    cap_pair_stats = _pair_stats(cap_by_date)
    equal_pair_stats = _pair_stats(equal_by_date)
    suspect_pairs = [
        {**stats, "pair": pair}
        for pair, stats in cap_pair_stats.items()
        if stats["max_abs_correlation"] is not None and stats["max_abs_correlation"] > threshold_abs
    ]
    measured_pairs = [stats for stats in cap_pair_stats.values() if stats["max_abs_correlation"] is not None]
    status = "insufficient_data" if not measured_pairs else ("suspect" if suspect_pairs else "ok")
    return {
        "status": status,
        "primary_metric": "cap_weighted_exposure_correlation",
        "threshold_abs": float(threshold_abs),
        "orthogonality_pairs": [list(pair) for pair in ORTHOGONALITY_PAIRS],
        "sample_dates": [item.isoformat() for item in sorted(cap_by_date)],
        "latest_date": latest_date.isoformat() if latest_date else None,
        "cap_weighted": {
            "matrix": cap_by_date.get(latest_date) if latest_date else {},
            "pair_stats": {f"{left}__{right}": stats for (left, right), stats in cap_pair_stats.items()},
            "suspect_pairs": suspect_pairs,
        },
        "diagnostic_equal_weighted": {
            "label": "diagnostic-only",
            "matrix": equal_by_date.get(latest_date) if latest_date else {},
            "pair_stats": {f"{left}__{right}": stats for (left, right), stats in equal_pair_stats.items()},
        },
    }


def _exposures_by_code(rows: list[Mapping[str, Any]], *, factors: tuple[str, ...]) -> dict[str, dict[str, float]]:
    allowed = set(factors)
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        factor = str(row.get("factor") or "")
        value = to_float(row.get("value"))
        if not code or factor not in allowed or value is None:
            continue
        out.setdefault(code, {})[factor] = float(value)
    return out


def _context_by_date(
    context_by_date_code: Mapping[tuple[date, str], Mapping[str, Any]],
) -> dict[date, dict[str, Mapping[str, Any]]]:
    out: dict[date, dict[str, Mapping[str, Any]]] = {}
    for (ctx_date, code), row in context_by_date_code.items():
        out.setdefault(ctx_date, {})[str(code).upper()] = row
    return out


def _weights_for_date(
    context_for_date: Mapping[str, Mapping[str, Any]],
) -> dict[str, float]:
    weights: dict[str, float] = {}
    for code, row in context_for_date.items():
        value = to_float(row.get("mcap"))
        if value is not None and value > 0:
            weights[str(code).upper()] = float(value)
    return weights


def _correlation_matrix(
    exposures: dict[str, dict[str, float]],
    *,
    factors: tuple[str, ...],
    weights: dict[str, float] | None,
    eligible_codes: set[str] | None = None,
) -> dict[str, dict[str, float | None]]:
    if weights is not None:
        eligible = set(weights)
    else:
        eligible = set(eligible_codes or exposures)
    codes = sorted(code for code in eligible if code in exposures)
    if not codes:
        return {factor: {other: None for other in factors} for factor in factors}
    values = np.full((len(codes), len(factors)), np.nan, dtype=float)
    for row_idx, code in enumerate(codes):
        row = exposures.get(code) or {}
        for col_idx, factor in enumerate(factors):
            value = row.get(factor)
            if value is not None:
                values[row_idx, col_idx] = float(value)
    weight_array = None
    if weights is not None:
        weight_array = np.asarray([weights.get(code, 0.0) for code in codes], dtype=float)
    matrix = _dense_correlation_matrix(values, factors=factors, weights=weight_array)
    return {
        factor: {
            other: matrix[i][j]
            for j, other in enumerate(factors)
        }
        for i, factor in enumerate(factors)
    }


def _dense_correlation_matrix(
    values: np.ndarray,
    *,
    factors: tuple[str, ...],
    weights: np.ndarray | None,
) -> list[list[float | None]]:
    out: list[list[float | None]] = []
    for i, left in enumerate(factors):
        out_row: list[float | None] = []
        for j, right in enumerate(factors):
            x = values[:, i]
            y = values[:, j]
            mask = np.isfinite(x) & np.isfinite(y)
            if weights is not None:
                mask &= weights > 0
            if int(mask.sum()) < 3:
                out_row.append(None)
                continue
            if left == right:
                out_row.append(1.0)
                continue
            x_valid = x[mask]
            y_valid = y[mask]
            if weights is None:
                corr = np.corrcoef(x_valid, y_valid)[0, 1]
            else:
                w_valid = weights[mask]
                x_mean = float(np.average(x_valid, weights=w_valid))
                y_mean = float(np.average(y_valid, weights=w_valid))
                x_centered = x_valid - x_mean
                y_centered = y_valid - y_mean
                cov = float(np.average(x_centered * y_centered, weights=w_valid))
                x_var = float(np.average(x_centered * x_centered, weights=w_valid))
                y_var = float(np.average(y_centered * y_centered, weights=w_valid))
                corr = np.nan if x_var <= 0 or y_var <= 0 else cov / (x_var * y_var) ** 0.5
            out_row.append(None if not np.isfinite(corr) else float(corr))
        out.append(out_row)
    return out


def _pair_correlation(
    exposures: dict[str, dict[str, float]],
    left: str,
    right: str,
    *,
    weights: dict[str, float] | None,
    eligible_codes: set[str],
) -> float | None:
    pairs: list[tuple[float, float, float]] = []
    for code in eligible_codes:
        values = exposures.get(code) or {}
        if left not in values or right not in values:
            continue
        weight = weights.get(code, 1.0) if weights is not None else 1.0
        if weight <= 0:
            continue
        pairs.append((values[left], values[right], weight))
    if len(pairs) < 3:
        return None
    x = np.asarray([item[0] for item in pairs], dtype=float)
    y = np.asarray([item[1] for item in pairs], dtype=float)
    w = np.asarray([item[2] for item in pairs], dtype=float)
    if left == right:
        return 1.0
    if weights is None:
        corr = np.corrcoef(x, y)[0, 1]
        return None if not np.isfinite(corr) else float(corr)
    x_mean = float(np.average(x, weights=w))
    y_mean = float(np.average(y, weights=w))
    x_centered = x - x_mean
    y_centered = y - y_mean
    cov = float(np.average(x_centered * y_centered, weights=w))
    x_var = float(np.average(x_centered * x_centered, weights=w))
    y_var = float(np.average(y_centered * y_centered, weights=w))
    if x_var <= 0 or y_var <= 0:
        return None
    corr = cov / (x_var * y_var) ** 0.5
    return None if not np.isfinite(corr) else float(corr)


def _pair_stats(
    matrices_by_date: dict[date, dict[str, dict[str, float | None]]],
) -> dict[tuple[str, str], dict[str, Any]]:
    stats: dict[tuple[str, str], dict[str, Any]] = {}
    for left, right in ORTHOGONALITY_PAIRS:
        best_abs: float | None = None
        best_value: float | None = None
        best_date: date | None = None
        measured = 0
        for trade_date, matrix in sorted(matrices_by_date.items()):
            value = matrix.get(left, {}).get(right)
            if value is None:
                continue
            measured += 1
            abs_value = abs(float(value))
            if best_abs is None or abs_value > best_abs:
                best_abs = abs_value
                best_value = float(value)
                best_date = trade_date
        stats[(left, right)] = {
            "max_abs_correlation": best_abs,
            "correlation_at_max_abs": best_value,
            "date_at_max_abs": best_date.isoformat() if best_date else None,
            "measured_dates": measured,
        }
    return stats
