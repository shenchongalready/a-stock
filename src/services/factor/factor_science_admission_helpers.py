from __future__ import annotations

import math
from datetime import date
from typing import Any, Iterable


IS_END = date(2023, 12, 31)
OOS_START = date(2024, 1, 1)
COMPOSITE_FACTORS = frozenset(
    {
        "valuation",
        "quality",
        "growth",
        "leverage",
        "momentum",
        "liquidity",
        "event",
        "dividend_adjustment",
        "data_quality",
    }
)


def split_for_row(row: dict[str, Any]) -> str:
    split = str(row.get("split") or "").upper()
    if split in {"IS", "OOS"}:
        return split
    window_start = date_value(row.get("window_start"))
    window_end = date_value(row.get("window_end"))
    if window_end is not None and window_end <= IS_END:
        return "IS"
    if window_start is not None and window_start >= OOS_START:
        return "OOS"
    return "ROLLING_CROSS_SPLIT"


def coverage_denominator(rows: list[dict[str, Any]]) -> int | None:
    total = 0
    found = False
    for row in rows:
        for key in ("tradable_denominator", "oos_tradable_denominator", "coverage_denominator"):
            value = row.get(key)
            if value is not None:
                total += int(value)
                found = True
                break
        else:
            coverage = to_float(row.get("coverage") or row.get("oos_coverage"))
            samples = int(row.get("samples") or 0)
            if coverage and coverage > 0 and samples:
                total += int(round(samples / coverage))
                found = True
    return total if found else None


def weighted_mean(values: Iterable[tuple[Any, Any]]) -> float | None:
    numerator = 0.0
    denominator = 0.0
    for value, weight in values:
        parsed = to_float(value)
        parsed_weight = to_float(weight) or 0.0
        if parsed is None or parsed_weight <= 0:
            continue
        numerator += parsed * parsed_weight
        denominator += parsed_weight
    return numerator / denominator if denominator > 0 else None


def mean(values: Iterable[Any]) -> float | None:
    parsed = [to_float(value) for value in values]
    clean = [value for value in parsed if value is not None]
    return sum(clean) / len(clean) if clean else None


def signed(value: Any, sign: int | None) -> float | None:
    parsed = to_float(value)
    if parsed is None or sign not in (-1, 1):
        return None
    return parsed * sign


def one_sided_p_value(t_stat: float | None) -> float | None:
    if t_stat is None:
        return None
    return 0.5 * math.erfc(t_stat / math.sqrt(2.0))


def date_value(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        return date.fromisoformat(value[:10])
    return None


def to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def infer_family(factor_id: str) -> str:
    if factor_id in COMPOSITE_FACTORS:
        return "composite_dimension"
    if factor_id.startswith("alpha101_"):
        return "zoo:alpha101"
    if factor_id.startswith("gtja191_"):
        return "zoo:gtja191"
    if factor_id.startswith("qlib158_"):
        return "zoo:qlib158"
    if factor_id.startswith("academic_"):
        return "zoo:academic"
    return "zoo:unknown"


def is_zoo_family(family: Any) -> bool:
    return str(family or "").startswith("zoo:")
