from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from src.config.attribution_config import ATTRIBUTION_LINKING_METHOD, ATTRIBUTION_LINKING_TOLERANCE


def link_attribution_periods(
    periods: Sequence[Mapping[str, Any]],
    *,
    method: str | None = None,
    tolerance: float | None = None,
    return_key: str = "active",
) -> dict[str, Any]:
    """Link one-period attribution rows to compounded return."""
    selected_method = (method or ATTRIBUTION_LINKING_METHOD).lower()
    if selected_method != "carino":
        raise ValueError("method must be carino")
    selected_tolerance = ATTRIBUTION_LINKING_TOLERANCE if tolerance is None else float(tolerance)
    if selected_tolerance <= 0:
        raise ValueError("tolerance must be > 0")
    if return_key not in {"active", "total"}:
        raise ValueError("return_key must be active or total")

    prepared = [_prepare_period(period, return_key=return_key, index=idx) for idx, period in enumerate(periods)]
    usable = [period for period in prepared if period["usable"]]
    if not usable:
        raise ValueError("no complete periods for linking")

    factor_order = _factor_order(usable)
    linked_factors = {factor: 0.0 for factor in factor_order}
    linked_specific = 0.0
    linked_attribution_residual = 0.0
    log_total = 0.0
    compound_multiplier = 1.0
    period_rows: list[dict[str, float | int]] = []

    for period in usable:
        period_return = float(period["return"])
        if period_return <= -1.0:
            raise ValueError("period returns must be greater than -100% for log linking")
        period_log = math.log1p(period_return)
        period_scale = _safe_ratio(period_log, period_return)
        log_total += period_log
        compound_multiplier *= 1.0 + period_return
        period_rows.append(
            {
                "index": int(period["index"]),
                "return": period_return,
                "log_return": period_log,
                "period_linking_coefficient": period_scale,
            }
        )
        for factor in factor_order:
            linked_factors[factor] += float(period["factor_contributions"].get(factor, 0.0)) * period_scale
        linked_specific += float(period["specific"]) * period_scale
        linked_attribution_residual += float(period["attribution_residual"]) * period_scale

    compounded_return = compound_multiplier - 1.0
    final_scale = _safe_ratio(compounded_return, log_total)
    linked_factors = {factor: value * final_scale for factor, value in linked_factors.items()}
    linked_specific *= final_scale
    linked_attribution_residual *= final_scale

    factor_sum = float(sum(linked_factors.values()))
    linked_contribution_sum = factor_sum + linked_specific + linked_attribution_residual
    linking_residual = compounded_return - linked_contribution_sum
    missing = [period["missing"] for period in prepared if not period["usable"]]

    return {
        "method": selected_method,
        "return_key": return_key,
        "period_count": len(usable),
        "linked_return": compounded_return,
        "arithmetic_return_sum": float(sum(period["return"] for period in usable)),
        "log_return_sum": log_total,
        "final_linking_coefficient": final_scale,
        "periods": period_rows,
        "factor_contributions": [
            {"factor": factor, f"linked_{return_key}": value} for factor, value in linked_factors.items()
        ],
        "specific": {f"linked_{return_key}": linked_specific},
        "single_period_residual": {
            f"linked_{return_key}": linked_attribution_residual,
            "description": "Linked ATTR-1b residual from realized returns minus factor/specific model returns.",
        },
        "linking_residual": {
            return_key: linking_residual,
            "tolerance": selected_tolerance,
            "within_tolerance": abs(linking_residual) <= selected_tolerance,
            "description": "Residual from mapping additive one-period contributions to compounded return.",
        },
        "reconciliation": {
            "linked_factor_sum": factor_sum,
            f"linked_specific_{return_key}": linked_specific,
            f"linked_single_period_residual_{return_key}": linked_attribution_residual,
            f"linked_contribution_sum_before_linking_residual": linked_contribution_sum,
            f"linked_contribution_sum_with_linking_residual": linked_contribution_sum + linking_residual,
            f"compounded_{return_key}_return": compounded_return,
        },
        "coverage": {
            "input_periods": len(periods),
            "used_periods": len(usable),
            "missing": missing,
            "factors": factor_order,
        },
    }


def _prepare_period(period: Mapping[str, Any], *, return_key: str, index: int) -> dict[str, Any]:
    missing: list[str] = []
    period_return = _nested_float(period, ("returns", return_key))
    if period_return is None:
        missing.append(f"returns.{return_key}")
    factors: dict[str, float] = {}
    for item in period.get("factor_contributions", []) or []:
        if not isinstance(item, Mapping):
            continue
        factor = item.get("factor")
        value = _float_or_none(item.get(return_key))
        if factor is not None and value is not None:
            factors[str(factor)] = value
    if not factors:
        missing.append("factor_contributions")
    specific = _nested_float(period, ("specific", return_key))
    if specific is None:
        missing.append(f"specific.{return_key}")
    attribution_residual = _nested_float(period, ("residual", return_key))
    if attribution_residual is None:
        missing.append(f"residual.{return_key}")
    return {
        "index": index,
        "usable": not missing,
        "missing": {"index": index, "fields": missing},
        "return": period_return if period_return is not None else 0.0,
        "factor_contributions": factors,
        "specific": specific if specific is not None else 0.0,
        "attribution_residual": attribution_residual if attribution_residual is not None else 0.0,
    }


def _factor_order(periods: Sequence[Mapping[str, Any]]) -> list[str]:
    seen: dict[str, None] = {}
    for period in periods:
        for factor in period["factor_contributions"]:
            seen.setdefault(str(factor), None)
    return list(seen)


def _nested_float(values: Mapping[str, Any], path: tuple[str, str]) -> float | None:
    current: Any = values
    for key in path:
        if not isinstance(current, Mapping) or key not in current:
            return None
        current = current[key]
    return _float_or_none(current)


def _float_or_none(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _safe_ratio(numerator: float, denominator: float) -> float:
    if abs(denominator) < 1e-15:
        return 1.0
    return numerator / denominator
