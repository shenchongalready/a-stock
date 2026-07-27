"""Feasibility diagnostics for portfolio optimizer solver results."""

from __future__ import annotations

import math
from typing import Any, Callable

from src.quant.portfolio_optimizer import tca as optimizer_tca


def slack_diagnostics(data: dict[str, Any], settings: Any, cvxpy_loader: Callable[[], Any], precheck: Callable[[dict[str, Any], Any], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    reasons = precheck(data, settings)
    if reasons:
        return reasons
    cp = cvxpy_loader()
    n, k = data["x"].shape
    w = cp.Variable(n)
    y = cp.Variable(k)
    s_budget = cp.Variable(nonneg=True)
    s_turnover = cp.Variable(nonneg=True)
    s_weight = cp.Variable(nonneg=True)
    s_exposure = cp.Variable(nonneg=True)
    constraints = [y == data["x"].T @ w, cp.sum(w) >= 1.0 - settings.cash_max - s_budget, cp.sum(w) <= 1.0 - settings.cash_min + s_budget, w <= settings.max_weight + s_weight, cp.norm1(w - data["prev"]) <= settings.turnover_max + s_turnover]
    constraints.append(w >= settings.min_weight - s_weight if settings.long_only else w >= -settings.max_weight - s_weight)
    active_y = y - data["x"].T @ data["b"]
    for idx in data["style_indices"]:
        constraints += [active_y[idx] <= settings.style_active_bound + s_exposure, active_y[idx] >= -settings.style_active_bound - s_exposure]
    for idx in data["industry_indices"]:
        constraints += [active_y[idx] <= settings.industry_active_bound + s_exposure, active_y[idx] >= -settings.industry_active_bound - s_exposure]
    problem = cp.Problem(cp.Minimize(100 * s_budget + 10 * s_weight + 5 * s_turnover + s_exposure), constraints)
    try:
        problem.solve(solver="CLARABEL", verbose=False)
    except Exception as exc:  # noqa: BLE001
        return [{"constraint": "slack_diagnostic", "reason": str(exc)}]
    return [
        {"constraint": "budget", "required_slack": _value(s_budget)},
        {"constraint": "weight_bounds", "required_slack": _value(s_weight)},
        {"constraint": "turnover", "required_slack": _value(s_turnover)},
        {"constraint": "factor_exposure", "required_slack": _value(s_exposure)},
    ]


def binding_constraints(checks: dict[str, float], settings: Any) -> list[str]:
    tol = settings.constraint_tol * 10
    out = []
    if abs(checks["budget"] - (1.0 - settings.cash_min)) <= tol or abs(checks["budget"] - (1.0 - settings.cash_max)) <= tol:
        out.append("budget")
    if abs(checks["max_weight"] - settings.max_weight) <= tol:
        out.append("max_weight")
    if abs(checks["turnover"] - settings.turnover_max) <= tol:
        out.append("turnover")
    if abs(checks["tracking_error_annual"] - settings.te_max_annual) <= tol:
        out.append("tracking_error")
    out.extend(optimizer_tca.binding_constraints(checks, settings, tol))
    return out


def _value(expr: Any) -> float:
    return float(expr.value) if expr.value is not None else math.nan
