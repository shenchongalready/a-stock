from __future__ import annotations

import math
from typing import Any, Iterable


def number(
    value: Any,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    strict: bool = False,
) -> float | None:
    if value is None or value == "":
        return None
    try:
        number_value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number_value):
        return None
    if minimum is not None and (number_value <= minimum if strict else number_value < minimum):
        return None
    if maximum is not None and number_value > maximum:
        return None
    return number_value


def insufficient(component: str, *reasons: str, **metadata: Any) -> dict[str, Any]:
    return {
        "component": component,
        "status": "insufficient",
        "cost": None,
        "rate": None,
        "reasons": tuple(reason for reason in reasons if reason),
        **metadata,
    }


def safe_rate(cost: float, notional: float) -> float | None:
    return None if notional <= 0 else float(cost) / float(notional)


def quantile(values: Iterable[float], q: float) -> float:
    ordered = sorted(float(value) for value in values)
    if not ordered:
        raise ValueError("values must not be empty")
    if len(ordered) == 1:
        return ordered[0]
    position = q * (len(ordered) - 1)
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight
