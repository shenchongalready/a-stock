"""TCA hooks for the advisory portfolio optimizer."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from src.quant.tca.optimizer import convex_impact_weight_cost_terms


def cost_enabled(settings: Any) -> bool:
    return str(getattr(settings, "tca_cost_mode", "off")).lower() == "on"


def participation_enabled(settings: Any) -> bool:
    return str(getattr(settings, "tca_participation_constraint", "off")).lower() == "on"


def requested(settings: Any) -> bool:
    return cost_enabled(settings) or participation_enabled(settings)


def input_bundle(
    *,
    asset_count: int,
    adv_notional: Sequence[float] | None,
    sigma: Sequence[float] | None,
    aum: float | None,
) -> dict[str, Any]:
    adv = _optional_vector(adv_notional, "tca_adv_notional", asset_count)
    vol = _optional_vector(sigma, "tca_sigma", asset_count)
    capital = None if aum is None else float(aum)
    return {"adv": adv, "sigma": vol, "aum": capital}


def precheck(data: dict[str, Any], settings: Any) -> list[dict[str, Any]]:
    reasons: list[dict[str, Any]] = []
    if not requested(settings):
        return reasons
    tca = data.get("tca") or {}
    adv = tca.get("adv")
    vol = tca.get("sigma")
    capital = tca.get("aum")
    if capital is None or not math.isfinite(float(capital)) or float(capital) <= 0:
        reasons.append({"constraint": "tca_inputs", "reason": "missing_or_invalid_aum"})
    if (cost_enabled(settings) or participation_enabled(settings)) and not _positive_vector(adv):
        reasons.append({"constraint": "tca_inputs", "reason": "missing_or_invalid_adv"})
    if cost_enabled(settings) and not _non_negative_vector(vol):
        reasons.append({"constraint": "tca_inputs", "reason": "missing_or_invalid_sigma"})
    if reasons or not participation_enabled(settings):
        return reasons

    cap = float(getattr(settings, "tca_participation_cap", 0.0))
    if not 0 <= cap <= 1:
        return [{"constraint": "tca_participation", "reason": "invalid_participation_cap"}]
    max_delta = cap * np.asarray(adv, dtype=float) / float(capital)
    upper = np.minimum(float(settings.max_weight), data["prev"] + max_delta)
    if float(np.sum(upper)) < 1.0 - float(settings.cash_max) - float(settings.constraint_tol):
        reasons.append(
            {
                "constraint": "tca_participation",
                "reason": "participation cap below minimum invested",
                "capacity": float(np.sum(upper)),
                "required": float(1.0 - settings.cash_max),
            }
        )
    return reasons


def cost_expression(cp: Any, w: Any, data: dict[str, Any], settings: Any) -> Any:
    if not cost_enabled(settings):
        return 0.0
    tca = data["tca"]
    coeff = float(settings.tca_impact_coefficient) * tca["sigma"] * np.sqrt(float(tca["aum"]) / tca["adv"])
    return cp.sum(cp.multiply(coeff, cp.power(cp.abs(w - data["prev"]), 1.5)))


def constraints(cp: Any, w: Any, data: dict[str, Any], settings: Any) -> list[Any]:
    if not participation_enabled(settings):
        return []
    tca = data["tca"]
    return [cp.multiply(float(tca["aum"]), cp.abs(w - data["prev"])) <= float(settings.tca_participation_cap) * tca["adv"]]


def post_checks(weights: np.ndarray, data: dict[str, Any], settings: Any) -> dict[str, float | str | None]:
    checks: dict[str, float | str | None] = {}
    if not requested(settings):
        return checks
    tca = data.get("tca") or {}
    adv = tca.get("adv")
    vol = tca.get("sigma")
    capital = tca.get("aum")
    checks["tca_cost_mode"] = str(getattr(settings, "tca_cost_mode", "off"))
    checks["tca_participation_constraint"] = str(getattr(settings, "tca_participation_constraint", "off"))
    if participation_enabled(settings) and _positive_vector(adv) and capital:
        participation = float(capital) * np.abs(weights - data["prev"]) / np.asarray(adv, dtype=float)
        checks["tca_participation_max"] = float(np.max(participation)) if participation.size else 0.0
        checks["tca_participation_cap"] = float(settings.tca_participation_cap)
    if cost_enabled(settings) and _positive_vector(adv) and _non_negative_vector(vol) and capital:
        terms = convex_impact_weight_cost_terms(
            delta_weights=weights - data["prev"],
            adv_notional=adv,
            sigma=vol,
            aum=float(capital),
            impact_coefficient=float(settings.tca_impact_coefficient),
        )
        checks["tca_impact_cost_rate"] = _maybe_float(terms.get("total_cost_rate"))
        checks["tca_impact_cost"] = _maybe_float(terms.get("total_cost"))
        checks["tca_impact_coefficient_status"] = str(terms.get("coefficient_status") or "research_prior")
    return checks


def violations(checks: dict[str, Any], settings: Any, tol: float) -> list[str]:
    if participation_enabled(settings) and checks.get("tca_participation_max") is not None:
        if float(checks["tca_participation_max"]) > float(settings.tca_participation_cap) + tol:
            return ["tca_participation"]
    return []


def binding_constraints(checks: dict[str, Any], settings: Any, tol: float) -> list[str]:
    if participation_enabled(settings) and checks.get("tca_participation_max") is not None:
        if abs(float(checks["tca_participation_max"]) - float(settings.tca_participation_cap)) <= tol:
            return ["tca_participation"]
    return []


def _optional_vector(values: Sequence[float] | None, name: str, asset_count: int) -> np.ndarray | None:
    if values is None:
        return None
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 1 or arr.size != asset_count:
        raise ValueError(f"{name} dimension mismatch")
    return arr


def _positive_vector(values: Any) -> bool:
    return values is not None and bool(np.all(np.isfinite(values))) and bool(np.all(np.asarray(values, dtype=float) > 0))


def _non_negative_vector(values: Any) -> bool:
    return values is not None and bool(np.all(np.isfinite(values))) and bool(np.all(np.asarray(values, dtype=float) >= 0))


def _maybe_float(value: Any) -> float | None:
    return float(value) if value is not None and math.isfinite(float(value)) else None
