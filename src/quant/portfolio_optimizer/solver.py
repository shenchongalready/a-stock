from __future__ import annotations

import math
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Sequence

import numpy as np

from src.config import portfolio_optimizer_config as cfg
from src.config import tca_config
from src.quant.portfolio_optimizer.math import expected_return, portfolio_factor_exposure, portfolio_variance, tracking_error, turnover
from src.quant.portfolio_optimizer import tca as optimizer_tca
from src.quant.portfolio_optimizer.solver_diagnostics import binding_constraints, slack_diagnostics


class OptimizerDependencyError(RuntimeError):
    """Raised when optional optimizer dependencies are not installed."""


@dataclass(frozen=True)
class OptimizerSettings:
    solver: str = cfg.PORTFOLIO_OPTIMIZER_SOLVER
    risk_aversion: float = cfg.PORTFOLIO_OPTIMIZER_RISK_AVERSION
    turnover_cost: float = cfg.PORTFOLIO_OPTIMIZER_TURNOVER_COST
    te_max_annual: float = cfg.PORTFOLIO_OPTIMIZER_TE_MAX_ANNUAL
    turnover_max: float = cfg.PORTFOLIO_OPTIMIZER_TURNOVER_MAX
    max_weight: float = cfg.PORTFOLIO_OPTIMIZER_MAX_WEIGHT
    min_weight: float = cfg.PORTFOLIO_OPTIMIZER_MIN_WEIGHT
    long_only: bool = cfg.PORTFOLIO_OPTIMIZER_LONG_ONLY
    industry_active_bound: float = cfg.PORTFOLIO_OPTIMIZER_INDUSTRY_ACTIVE_BOUND
    style_active_bound: float = cfg.PORTFOLIO_OPTIMIZER_STYLE_ACTIVE_BOUND
    cash_min: float = cfg.PORTFOLIO_OPTIMIZER_CASH_MIN
    cash_max: float = cfg.PORTFOLIO_OPTIMIZER_CASH_MAX
    solver_time_limit_sec: float = cfg.PORTFOLIO_OPTIMIZER_SOLVER_TIME_LIMIT_SEC
    constraint_tol: float = cfg.PORTFOLIO_OPTIMIZER_CONSTRAINT_TOL
    trading_days_per_year: float = cfg.PORTFOLIO_OPTIMIZER_TRADING_DAYS_PER_YEAR
    tca_cost_mode: str = tca_config.TCA_OPTIMIZER_COST_MODE
    tca_participation_constraint: str = tca_config.TCA_OPTIMIZER_PARTICIPATION_CONSTRAINT
    tca_participation_cap: float = tca_config.TCA_PARTICIPATION_CAP
    tca_impact_coefficient: float = tca_config.TCA_IMPACT_COEFFICIENT


def solve_mean_variance_portfolio(
    *,
    alpha: Sequence[float],
    exposures: Sequence[Sequence[float]],
    factor_covariance: Sequence[Sequence[float]],
    specific_variance: Sequence[float],
    benchmark_weights: Sequence[float],
    previous_weights: Sequence[float],
    factor_names: Sequence[str],
    settings: OptimizerSettings | None = None,
    tca_adv_notional: Sequence[float] | None = None,
    tca_sigma: Sequence[float] | None = None,
    tca_aum: float | None = None,
) -> dict[str, Any]:
    """Solve advisory-only continuous mean-variance portfolio weights."""
    settings = settings or OptimizerSettings()
    data = _inputs(
        alpha,
        exposures,
        factor_covariance,
        specific_variance,
        benchmark_weights,
        previous_weights,
        factor_names,
        tca_adv_notional=tca_adv_notional,
        tca_sigma=tca_sigma,
        tca_aum=tca_aum,
    )
    precheck = _precheck(data, settings)
    if precheck:
        return {"status": "infeasible", "weights": [], "diagnostics": {"infeasible_reasons": precheck}}
    cp = _cvxpy()
    n, k = data["x"].shape
    w = cp.Variable(n)
    y = cp.Variable(k)
    active = w - data["b"]
    active_y = y - data["x"].T @ data["b"]
    risk_expr = cp.quad_form(y, cp.psd_wrap(data["f"])) + cp.sum(cp.multiply(data["delta"], cp.square(w)))
    trade_cost_expr = settings.turnover_cost * cp.norm1(w - data["prev"])
    tca_cost_expr = optimizer_tca.cost_expression(cp, w, data, settings)
    objective = cp.Maximize(data["alpha"] @ w - 0.5 * settings.risk_aversion * risk_expr - trade_cost_expr - tca_cost_expr)
    constraints = _constraints(cp, w, y, active, active_y, data, settings, include_te=settings.solver.lower() != "osqp")
    started = perf_counter()
    problem = cp.Problem(objective, constraints)
    dcp = problem.is_dcp()
    try:
        problem.solve(solver=_solver_name(settings), verbose=False, **_solver_options(settings))
    except Exception as exc:  # noqa: BLE001 - report solver failure without fabricating weights
        return {"status": "solver_error", "weights": [], "diagnostics": {"error": str(exc), "solver": settings.solver}}
    elapsed_ms = (perf_counter() - started) * 1000.0
    if problem.status not in {cp.OPTIMAL, cp.OPTIMAL_INACCURATE} or w.value is None:
        return {
            "status": "infeasible" if problem.status in {cp.INFEASIBLE, cp.INFEASIBLE_INACCURATE} else "solver_error",
            "weights": [],
            "diagnostics": {
                "solver_status": problem.status,
                "solve_time_ms": elapsed_ms,
                "infeasible_reasons": slack_diagnostics(data, settings, _cvxpy, _precheck),
                **({"dcp": dcp} if optimizer_tca.requested(settings) else {}),
            },
        }
    weights = np.asarray(w.value, dtype=float)
    post = _post_check(weights, data, settings)
    status = "optimal_inaccurate" if problem.status == cp.OPTIMAL_INACCURATE else "optimal"
    if post["violations"]:
        return {"status": "solver_error", "weights": [], "diagnostics": {"solver_status": problem.status, **post}}
    return {
        "status": status,
        "weights": [float(max(value, 0.0)) if settings.long_only else float(value) for value in weights],
        "objective_value": float(problem.value) if problem.value is not None else None,
        "diagnostics": {
            "solver_status": problem.status,
            "solver": settings.solver,
            "solve_time_ms": elapsed_ms,
            "iterations": getattr(problem.solver_stats, "num_iters", None),
            **({"dcp": dcp} if optimizer_tca.requested(settings) else {}),
            **post,
        },
    }


def annual_te_to_period(te_annual: float, trading_days_per_year: float = cfg.PORTFOLIO_OPTIMIZER_TRADING_DAYS_PER_YEAR) -> float:
    """Convert annualized TE bound to the daily covariance period."""
    return float(te_annual) / math.sqrt(float(trading_days_per_year))


def _constraints(cp: Any, w: Any, y: Any, active: Any, active_y: Any, data: dict[str, Any], settings: OptimizerSettings, *, include_te: bool) -> list[Any]:
    constraints = [
        y == data["x"].T @ w,
        cp.sum(w) >= 1.0 - settings.cash_max,
        cp.sum(w) <= 1.0 - settings.cash_min,
        w <= settings.max_weight,
        cp.norm1(w - data["prev"]) <= settings.turnover_max,
    ]
    constraints.append(w >= settings.min_weight if settings.long_only else w >= -settings.max_weight)
    for idx in data["style_indices"]:
        constraints += [active_y[idx] <= settings.style_active_bound, active_y[idx] >= -settings.style_active_bound]
    for idx in data["industry_indices"]:
        constraints += [active_y[idx] <= settings.industry_active_bound, active_y[idx] >= -settings.industry_active_bound]
    if include_te and settings.te_max_annual > 0:
        constraints.append(cp.norm(cp.hstack([data["factor_sqrt"].T @ active_y, cp.multiply(data["sqrt_delta"], active)]), 2) <= annual_te_to_period(settings.te_max_annual, settings.trading_days_per_year))
    constraints.extend(optimizer_tca.constraints(cp, w, data, settings))
    return constraints


def _post_check(weights: np.ndarray, data: dict[str, Any], settings: OptimizerSettings) -> dict[str, Any]:
    tol = settings.constraint_tol
    factor_exposure = portfolio_factor_exposure(weights, data["x"])
    active_exposure = factor_exposure - portfolio_factor_exposure(data["b"], data["x"])
    te_period = tracking_error(weights, data["b"], data["x"], data["f"], data["delta"])
    checks = {
        "budget": float(np.sum(weights)),
        "max_weight": float(np.max(weights)) if weights.size else 0.0,
        "min_weight": float(np.min(weights)) if weights.size else 0.0,
        "turnover": turnover(weights, data["prev"]),
        "tracking_error_period": te_period,
        "tracking_error_annual": te_period * math.sqrt(settings.trading_days_per_year),
        "expected_return": expected_return(data["alpha"], weights),
        "turnover_cost": settings.turnover_cost * turnover(weights, data["prev"]),
        "variance": portfolio_variance(weights, data["x"], data["f"], data["delta"]),
        "style_active_max": _max_abs(active_exposure, data["style_indices"]),
        "industry_active_max": _max_abs(active_exposure, data["industry_indices"]),
    }
    checks.update(optimizer_tca.post_checks(weights, data, settings))
    violations: list[str] = []
    if checks["budget"] < 1.0 - settings.cash_max - tol or checks["budget"] > 1.0 - settings.cash_min + tol:
        violations.append("budget")
    if settings.long_only and checks["min_weight"] < settings.min_weight - tol:
        violations.append("long_only")
    if checks["max_weight"] > settings.max_weight + tol:
        violations.append("max_weight")
    if checks["turnover"] > settings.turnover_max + tol:
        violations.append("turnover")
    te_enforced = settings.solver.lower() != "osqp"
    if te_enforced and settings.te_max_annual > 0 and checks["tracking_error_annual"] > settings.te_max_annual + tol:
        violations.append("tracking_error")
    if checks["style_active_max"] > settings.style_active_bound + tol:
        violations.append("style_active")
    if checks["industry_active_max"] > settings.industry_active_bound + tol:
        violations.append("industry_active")
    violations.extend(optimizer_tca.violations(checks, settings, tol))
    return {
        "checks": checks,
        "violations": violations,
        "binding_constraints": binding_constraints(checks, settings),
        "te_enforced": te_enforced,
        "tracking_error_enforced": te_enforced,
    }


def _inputs(
    alpha: Sequence[float],
    exposures: Sequence[Sequence[float]],
    factor_covariance: Sequence[Sequence[float]],
    specific_variance: Sequence[float],
    benchmark_weights: Sequence[float],
    previous_weights: Sequence[float],
    factor_names: Sequence[str],
    *,
    tca_adv_notional: Sequence[float] | None = None,
    tca_sigma: Sequence[float] | None = None,
    tca_aum: float | None = None,
) -> dict[str, Any]:
    alpha_arr = _vector(alpha, "alpha")
    x = _matrix(exposures, "exposures")
    f = _matrix(factor_covariance, "factor_covariance")
    delta = _vector(specific_variance, "specific_variance")
    b = _vector(benchmark_weights, "benchmark_weights")
    prev = _vector(previous_weights, "previous_weights")
    if x.shape[0] != alpha_arr.size or delta.size != alpha_arr.size or b.size != alpha_arr.size or prev.size != alpha_arr.size:
        raise ValueError("asset dimension mismatch")
    if f.shape != (x.shape[1], x.shape[1]) or len(factor_names) != x.shape[1]:
        raise ValueError("factor dimension mismatch")
    if np.any(delta < 0):
        raise ValueError("specific_variance must be non-negative")
    f_psd = _sym_psd(f)
    return {
        "alpha": alpha_arr,
        "x": x,
        "f": f_psd,
        "delta": delta,
        "sqrt_delta": np.sqrt(delta),
        "b": b,
        "prev": prev,
        "factor_names": list(factor_names),
        "style_indices": _factor_indices(factor_names, "style"),
        "industry_indices": _factor_indices(factor_names, "industry"),
        "factor_sqrt": _factor_sqrt(f_psd),
        "tca": optimizer_tca.input_bundle(asset_count=alpha_arr.size, adv_notional=tca_adv_notional, sigma=tca_sigma, aum=tca_aum),
    }


def _precheck(data: dict[str, Any], settings: OptimizerSettings) -> list[dict[str, Any]]:
    n = data["alpha"].size
    min_invested = 1.0 - settings.cash_max
    reasons: list[dict[str, Any]] = []
    if n <= 0:
        reasons.append({"constraint": "universe", "reason": "empty universe"})
    if n * settings.max_weight < min_invested - settings.constraint_tol:
        reasons.append({"constraint": "max_weight", "reason": "n * max_weight below minimum invested", "capacity": n * settings.max_weight, "required": min_invested})
    if settings.long_only and np.sum(np.maximum(data["prev"], 0.0)) <= 0 and settings.turnover_max < min_invested - settings.constraint_tol:
        reasons.append({"constraint": "turnover", "reason": "turnover too small to reach invested budget from previous weights"})
    reasons.extend(optimizer_tca.precheck(data, settings))
    return reasons


def _cvxpy() -> Any:
    try:
        import cvxpy as cp
    except ImportError as exc:
        raise OptimizerDependencyError("Portfolio optimizer requires optional dependencies: pip install -e '.[opt]'") from exc
    return cp


def _solver_name(settings: OptimizerSettings) -> str:
    return "OSQP" if settings.solver.lower() == "osqp" else "CLARABEL"


def _solver_options(settings: OptimizerSettings) -> dict[str, Any]:
    return {"time_limit": settings.solver_time_limit_sec} if settings.solver.lower() == "clarabel" else {}


def _factor_indices(names: Sequence[str], kind: str) -> list[int]:
    return [idx for idx, name in enumerate(names) if (str(name).startswith("industry:") if kind == "industry" else str(name).startswith("style:"))]


def _factor_sqrt(matrix: np.ndarray) -> np.ndarray:
    vals, vecs = np.linalg.eigh(_sym_psd(matrix))
    return vecs @ np.diag(np.sqrt(np.clip(vals, 0.0, None)))


def _sym_psd(matrix: np.ndarray) -> np.ndarray:
    sym = (matrix + matrix.T) / 2.0
    vals, vecs = np.linalg.eigh(sym)
    return vecs @ np.diag(np.clip(vals, 0.0, None)) @ vecs.T


def _max_abs(values: np.ndarray, indices: list[int]) -> float:
    return float(np.max(np.abs(values[indices]))) if indices else 0.0


def _vector(values: Sequence[float], name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 1:
        raise ValueError(f"{name} must be a vector")
    return arr


def _matrix(values: Sequence[Sequence[float]], name: str) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 2:
        raise ValueError(f"{name} must be a matrix")
    return arr
