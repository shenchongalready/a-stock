from __future__ import annotations

import math
from datetime import date
from typing import Any, Mapping, Sequence

import numpy as np

from src.quant.portfolio_optimizer.math import expected_return, risk_decomposition, tracking_error, turnover
from src.quant.portfolio_optimizer import tca as optimizer_tca
from src.quant.portfolio_optimizer.pit_inputs import (
    as_of_date,
    benchmark_weights,
    code,
    factor_covariance,
    max_date,
    prepared_rows,
    specific_risk,
    style_exposures,
)
from src.quant.portfolio_optimizer.solver import OptimizerSettings, solve_mean_variance_portfolio
from src.quant.risk_model.neutralization import neutralize_signal_by_risk_exposures, risk_model_neutralization_factor_names
from src.quant.tca.pit import build_tca_liquidity_snapshot
from src.repositories import risk_model_repository


def optimize_portfolio_as_of(
    *,
    as_of: date | str,
    alpha_by_code: Mapping[str, float],
    previous_weights: Mapping[str, float],
    benchmark_index_code: str = "000300.SH",
    settings: OptimizerSettings | None = None,
    neutralize_preset: str = "risk",
    aum: float | None = None,
) -> dict[str, Any]:
    """Assemble PIT inputs and solve an advisory-only target portfolio."""
    settings = settings or OptimizerSettings()
    decision_date = as_of_date(as_of)
    benchmark = benchmark_weights(benchmark_index_code, decision_date)
    codes = sorted(set(benchmark) & {code(item) for item in alpha_by_code} & {code(item) for item in previous_weights})
    if not codes:
        return _insufficient(decision_date, benchmark_index_code, {"empty_universe": {"count": 0, "samples": []}}, aum=aum)

    cov_rows = risk_model_repository.factor_covariance_as_of(decision_date, exact=False)
    factors, factor_cov = factor_covariance(cov_rows)
    if not factors:
        return _insufficient(decision_date, benchmark_index_code, {"missing_factor_covariance": {"count": len(codes), "samples": codes[:5]}}, aum=aum)

    specific_rows = risk_model_repository.specific_risk_as_of(decision_date, ts_codes=codes, exact=False)
    style_rows = risk_model_repository.factor_exposures_as_of(decision_date, ts_codes=codes, exact=False)
    context = risk_model_repository.load_exposure_panel_context(decision_date, ts_codes=codes)
    rows, missing = prepared_rows(
        codes=codes,
        alpha_by_code=alpha_by_code,
        previous_weights=previous_weights,
        benchmark_weights=benchmark,
        specific=specific_risk(specific_rows),
        styles=style_exposures(style_rows),
        context=context,
        factors=factors,
    )
    if len(rows) <= len(factors):
        missing["insufficient_complete_rows"] = {"count": len(rows), "samples": [row["ts_code"] for row in rows[:5]]}
        return _insufficient(decision_date, benchmark_index_code, missing, factors=factors, aum=aum)

    neutralized = _neutralized_alpha(rows, preset=neutralize_preset)
    rows = [row for row in rows if row["ts_code"] in neutralized["alpha"]]
    if len(rows) <= len(factors):
        missing["insufficient_neutralized_rows"] = {"count": len(rows), "samples": [row["ts_code"] for row in rows[:5]]}
        return _insufficient(decision_date, benchmark_index_code, missing, factors=factors, neutralization=neutralized["diagnostics"], aum=aum)

    arrays = _arrays(rows, factors, neutralized["alpha"])
    tca_inputs = _tca_inputs(decision_date, rows, arrays, settings=settings, aum=aum)
    if tca_inputs["missing"]:
        missing["missing_tca_liquidity"] = tca_inputs["missing"]
        return _insufficient(decision_date, benchmark_index_code, missing, factors=factors, neutralization=neutralized["diagnostics"], aum=aum)
    solver_result = solve_mean_variance_portfolio(
        alpha=arrays["alpha"],
        exposures=arrays["exposures"],
        factor_covariance=factor_cov,
        specific_variance=arrays["specific_variance"],
        benchmark_weights=arrays["benchmark_weights"],
        previous_weights=arrays["previous_weights"],
        factor_names=factors,
        settings=settings,
        tca_adv_notional=tca_inputs["adv_notional"],
        tca_sigma=tca_inputs["sigma"],
        tca_aum=tca_inputs["aum"],
    )
    return _result_contract(
        as_of_date=decision_date,
        benchmark_index_code=benchmark_index_code,
        rows=rows,
        arrays=arrays,
        factors=factors,
        factor_cov=factor_cov,
        solver_result=solver_result,
        missing=missing,
        neutralization=neutralized["diagnostics"],
        provenance=_provenance(decision_date, cov_rows, specific_rows, style_rows, tca_inputs=tca_inputs),
        trading_days_per_year=settings.trading_days_per_year,
        aum=aum,
    )


def _neutralized_alpha(rows: list[dict[str, Any]], *, preset: str) -> dict[str, Any]:
    industries = sorted({str(row["industry_code"]) for row in rows if row.get("industry_code")})
    factors = risk_model_neutralization_factor_names(industries=industries, preset=preset)
    neutral_rows = neutralize_signal_by_risk_exposures(
        [{"ts_code": row["ts_code"], "signal": row["raw_alpha"], "mcap": row["mcap"], "exposures": row["exposures"]} for row in rows],
        factor_names=factors["factor_names"],
    )
    return {
        "alpha": {str(row["ts_code"]): float(row["neutralized_signal"]) for row in neutral_rows["rows"]},
        "diagnostics": {**neutral_rows["diagnostics"], "preset": factors["preset"], "style_factors": factors["style_factors"]},
    }


def _arrays(rows: list[dict[str, Any]], factors: Sequence[str], neutralized_alpha: Mapping[str, float]) -> dict[str, list[Any]]:
    return {
        "ts_codes": [row["ts_code"] for row in rows],
        "alpha": [neutralized_alpha[row["ts_code"]] for row in rows],
        "raw_alpha": [row["raw_alpha"] for row in rows],
        "exposures": [[float(row["exposures"][factor]) for factor in factors] for row in rows],
        "factor_names": list(factors),
        "specific_variance": [row["specific_variance"] for row in rows],
        "benchmark_weights": [row["benchmark_weight"] for row in rows],
        "previous_weights": [row["previous_weight"] for row in rows],
    }


def _tca_inputs(as_of: date, rows: list[dict[str, Any]], arrays: dict[str, list[Any]], *, settings: OptimizerSettings, aum: float | None) -> dict[str, Any]:
    if not optimizer_tca.requested(settings):
        return {"adv_notional": None, "sigma": None, "aum": None, "snapshot_settings": None, "missing": {}}
    if aum is None or not math.isfinite(float(aum)) or float(aum) <= 0:
        return {"adv_notional": None, "sigma": None, "aum": None, "snapshot_settings": None, "missing": {"count": len(rows), "samples": arrays["ts_codes"][:5], "reason": "missing_aum"}}
    codes = [str(code) for code in arrays["ts_codes"]]
    previous = {code: float(weight) for code, weight in zip(codes, arrays["previous_weights"], strict=True)}
    snapshot = build_tca_liquidity_snapshot(as_of=as_of, target_weights=previous, previous_weights=previous, aum=float(aum), universe=codes)
    by_code = {str(row.get("ts_code")): row for row in snapshot.get("rows", [])}
    adv: list[float] = []
    sigma: list[float] = []
    missing: list[dict[str, Any]] = []
    for code in codes:
        row = by_code.get(code)
        liquidity = row.get("liquidity") if row else {}
        reasons = _tca_missing_reasons(row, settings)
        if reasons:
            missing.append({"ts_code": code, "reasons": reasons})
        adv.append(float(liquidity.get("adv_notional") or 0.0))
        sigma.append(float(liquidity.get("sigma") or 0.0))
    if missing:
        return {"adv_notional": None, "sigma": None, "aum": None, "snapshot_settings": snapshot.get("settings"), "missing": {"count": len(missing), "samples": missing[:5]}}
    return {"adv_notional": adv, "sigma": sigma, "aum": float(aum), "snapshot_settings": snapshot.get("settings"), "missing": {}}


def _tca_missing_reasons(row: Mapping[str, Any] | None, settings: OptimizerSettings) -> list[str]:
    if not row:
        return ["missing_liquidity_row"]
    liquidity = row.get("liquidity") or {}
    reasons: list[str] = []
    tradable = row.get("tradable") or {}
    if tradable.get("is_tradable") is not True:
        reasons.append("not_tradable")
    if liquidity.get("adv_notional") is None:
        reasons.append("insufficient_adv")
    if optimizer_tca.cost_enabled(settings) and liquidity.get("sigma") is None:
        reasons.append("insufficient_sigma")
    return reasons


def _result_contract(
    *,
    as_of_date: date,
    benchmark_index_code: str,
    rows: list[dict[str, Any]],
    arrays: dict[str, list[Any]],
    factors: list[str],
    factor_cov: list[list[float]],
    solver_result: dict[str, Any],
    missing: dict[str, Any],
    neutralization: dict[str, Any],
    provenance: dict[str, Any],
    trading_days_per_year: float,
    aum: float | None,
) -> dict[str, Any]:
    status = str(solver_result.get("status") or "solver_error")
    weights = [float(value) for value in solver_result.get("weights") or []]
    checks = (solver_result.get("diagnostics") or {}).get("checks") or {}
    result = {
        "status": status,
        "as_of": as_of_date.isoformat(),
        "aum": _normalized_aum(aum),
        "benchmark_index_code": benchmark_index_code,
        "target_weights": _target_weights(rows, arrays, weights),
        "expected_te_annual": checks.get("tracking_error_annual"),
        "turnover": checks.get("turnover"),
        "expected_return": checks.get("expected_return"),
        "risk_decomposition": _risk(weights, arrays, factor_cov, factors, trading_days_per_year=trading_days_per_year) if weights else None,
        "active_exposure": _active_exposure(weights, arrays, factors) if weights else {"style": {}, "industry": {}, "all": {}},
        "binding_constraints": (solver_result.get("diagnostics") or {}).get("binding_constraints", []),
        "feasibility": {
            "status": status,
            "violations": (solver_result.get("diagnostics") or {}).get("violations", []),
            "infeasible_reasons": (solver_result.get("diagnostics") or {}).get("infeasible_reasons", []),
        },
        "missing": missing,
        "neutralization": neutralization,
        "provenance": provenance,
    }
    if provenance.get("tca_optimizer") is not None:
        result["tca_optimizer"] = {"mode": "cost_aware", "parameters": provenance["tca_optimizer"].get("settings"), "checks": {key: value for key, value in checks.items() if str(key).startswith("tca_")}}
    return result


def _risk(weights: list[float], arrays: dict[str, list[Any]], factor_cov: list[list[float]], factors: list[str], *, trading_days_per_year: float) -> dict[str, Any]:
    result = risk_decomposition(weights, arrays["exposures"], factor_cov, arrays["specific_variance"], factor_names=factors)
    result["tracking_error_annual"] = tracking_error(weights, arrays["benchmark_weights"], arrays["exposures"], factor_cov, arrays["specific_variance"]) * math.sqrt(float(trading_days_per_year))
    result["turnover"] = turnover(weights, arrays["previous_weights"])
    result["expected_return"] = expected_return(arrays["alpha"], weights)
    return result


def _active_exposure(weights: list[float], arrays: dict[str, list[Any]], factors: Sequence[str]) -> dict[str, dict[str, float]]:
    active = np.asarray(weights, dtype=float) - np.asarray(arrays["benchmark_weights"], dtype=float)
    values = np.asarray(arrays["exposures"], dtype=float).T @ active
    all_values = {factor: float(value) for factor, value in zip(factors, values, strict=True)}
    return {
        "style": {key: value for key, value in all_values.items() if key.startswith("style:")},
        "industry": {key: value for key, value in all_values.items() if key.startswith("industry:")},
        "all": all_values,
    }


def _target_weights(rows: list[dict[str, Any]], arrays: dict[str, list[Any]], weights: list[float]) -> list[dict[str, Any]]:
    return [
        {
            "ts_code": row["ts_code"],
            "weight": weights[idx],
            "benchmark_weight": row["benchmark_weight"],
            "previous_weight": row["previous_weight"],
            "alpha": arrays["alpha"][idx],
            "raw_alpha": row["raw_alpha"],
        }
        for idx, row in enumerate(rows)
        if weights
    ]


def _provenance(as_of: date, cov_rows: Sequence[Mapping[str, Any]], specific_rows: Sequence[Mapping[str, Any]], style_rows: Sequence[Mapping[str, Any]], *, tca_inputs: Mapping[str, Any] | None = None) -> dict[str, Any]:
    provenance = {
        "pit": "all optimizer inputs use records with date <= decision as_of",
        "risk_forecast_date": max_date(cov_rows, "trade_date"),
        "specific_risk_date": max_date(specific_rows, "trade_date"),
        "style_exposure_max_date": max_date(style_rows, "trade_date"),
        "decision_as_of": as_of.isoformat(),
    }
    if tca_inputs and tca_inputs.get("snapshot_settings") is not None:
        provenance["tca_optimizer"] = {"mode": "cost_aware", "settings": tca_inputs.get("snapshot_settings")}
    return provenance


def _insufficient(
    as_of: date,
    benchmark_index_code: str,
    missing: dict[str, Any],
    *,
    factors: list[str] | None = None,
    neutralization: dict[str, Any] | None = None,
    aum: float | None = None,
) -> dict[str, Any]:
    return {
        "status": "insufficient_data",
        "as_of": as_of.isoformat(),
        "aum": _normalized_aum(aum),
        "benchmark_index_code": benchmark_index_code,
        "target_weights": [],
        "expected_te_annual": None,
        "turnover": None,
        "expected_return": None,
        "risk_decomposition": None,
        "active_exposure": {"style": {}, "industry": {}, "all": {}},
        "binding_constraints": [],
        "feasibility": {"status": "insufficient_data", "violations": [], "infeasible_reasons": []},
        "missing": missing,
        "neutralization": neutralization or {},
        "provenance": {"decision_as_of": as_of.isoformat(), "factor_names": factors or []},
    }


def _normalized_aum(value: float | None) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None
