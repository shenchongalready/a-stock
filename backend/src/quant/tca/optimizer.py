"""Optimizer-safe transaction-cost expressions."""

from __future__ import annotations

import math
from typing import Any, Sequence

from src.quant.tca.common import insufficient, number


def convex_impact_weight_cost_terms(
    *,
    delta_weights: Sequence[float | int | None],
    adv_notional: Sequence[float | int | None],
    sigma: Sequence[float | int | None],
    aum: float | int | None,
    impact_coefficient: float | int | None,
) -> dict[str, Any]:
    """Return convex ``|delta_weight| ** 1.5`` impact cost terms.

    This is the optimizer-safe equivalent of square-root impact in weight
    space. It deliberately does not expose a raw ``sqrt(abs(delta_weight))``
    term, which would be concave in trade size.
    """

    if not (len(delta_weights) == len(adv_notional) == len(sigma)):
        raise ValueError("delta_weights, adv_notional, and sigma length mismatch")
    capital = number(aum, minimum=0.0, strict=True)
    coeff = number(impact_coefficient, minimum=0.0)
    if capital is None or coeff is None:
        return insufficient("convex_impact_weight_cost", "invalid_aum_or_impact_coefficient", coefficient_status="research_prior")
    terms: list[float] = []
    costs: list[float] = []
    insufficient_rows: list[dict[str, Any]] = []
    for idx, (raw_delta, raw_adv, raw_sigma) in enumerate(zip(delta_weights, adv_notional, sigma, strict=True)):
        delta = number(raw_delta)
        adv = number(raw_adv, minimum=0.0, strict=True)
        vol = number(raw_sigma, minimum=0.0)
        if delta is None or adv is None or vol is None:
            insufficient_rows.append({"index": idx, "reason": "invalid_delta_adv_or_sigma"})
            terms.append(math.nan)
            costs.append(math.nan)
            continue
        term = float(coeff) * float(vol) * math.sqrt(float(capital) / float(adv)) * (abs(float(delta)) ** 1.5)
        terms.append(term)
        costs.append(float(capital) * term)
    valid_terms = [value for value in terms if math.isfinite(value)]
    return {
        "component": "convex_impact_weight_cost",
        "status": "ok" if not insufficient_rows else "partial" if valid_terms else "insufficient",
        "cost_rate_terms": terms,
        "cost_terms": costs,
        "total_cost_rate": sum(valid_terms) if valid_terms else None,
        "total_cost": sum(value for value in costs if math.isfinite(value)) if valid_terms else None,
        "power": 1.5,
        "coefficient_status": "research_prior",
        "insufficient": insufficient_rows,
    }
