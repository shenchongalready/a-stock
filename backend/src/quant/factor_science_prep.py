from __future__ import annotations

import math
from collections import defaultdict
from datetime import date
from statistics import median
from typing import Any, Iterable, Sequence


def monthly_non_overlapping_dates(open_days: Sequence[date], *, start: date, end: date, horizon: int) -> list[date]:
    """First open day per month with enough forward horizon available."""
    index = {day: idx for idx, day in enumerate(open_days)}
    by_month: dict[tuple[int, int], date] = {}
    for day in open_days:
        if day < start or day > end:
            continue
        idx = index.get(day)
        if idx is None or idx + max(int(horizon), 1) >= len(open_days):
            continue
        by_month.setdefault((day.year, day.month), day)
    return [by_month[key] for key in sorted(by_month)]


def factor_batches(factor_ids: Sequence[str], *, batch_size: int) -> list[list[str]]:
    size = max(int(batch_size), 1)
    values = [str(item) for item in factor_ids if str(item or "").strip()]
    return [values[index : index + size] for index in range(0, len(values), size)]


def non_overlapping_t_stat(values: Iterable[Any]) -> float | None:
    nums = [float(value) for value in values if _is_finite(value)]
    if len(nums) < 2:
        return None
    mean = sum(nums) / len(nums)
    variance = sum((value - mean) ** 2 for value in nums) / (len(nums) - 1)
    std = math.sqrt(variance)
    if std <= 0:
        return None
    return mean / std * math.sqrt(len(nums))


def top_quintile_turnover(rows: list[dict[str, Any]], *, higher_is_better: bool) -> float | None:
    by_date: dict[date, list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        trade_date = row.get("trade_date")
        code = str(row.get("ts_code") or "")
        value = row.get("factor_value")
        if not isinstance(trade_date, date) or not code or not _is_finite(value):
            continue
        signal = float(value) if higher_is_better else -float(value)
        by_date[trade_date].append((code, signal))
    previous: set[str] | None = None
    turnovers: list[float] = []
    for trade_date in sorted(by_date):
        ranked = sorted(by_date[trade_date], key=lambda item: item[1], reverse=True)
        if not ranked:
            continue
        top_n = max(1, len(ranked) // 5)
        current = {code for code, _ in ranked[:top_n]}
        if previous:
            turnovers.append(1.0 - len(current & previous) / max(len(current), 1))
        previous = current
    return round(sum(turnovers) / len(turnovers), 6) if turnovers else None


def series_distribution(values: Iterable[Any]) -> dict[str, Any]:
    nums = sorted(float(value) for value in values if _is_finite(value))
    if not nums:
        return {"count": 0}

    def q(pct: float) -> float:
        idx = min(len(nums) - 1, max(0, round((len(nums) - 1) * pct)))
        return round(nums[idx], 6)

    return {
        "count": len(nums),
        "min": q(0),
        "p25": q(0.25),
        "median": round(median(nums), 6),
        "p75": q(0.75),
        "max": q(1),
    }


def estimate_runtime_seconds(
    *,
    calibration_seconds: float,
    calibration_factors: int,
    calibration_months: int,
    total_factors: int,
    total_months: int,
    horizons: int,
) -> float | None:
    if calibration_seconds <= 0 or calibration_factors <= 0 or calibration_months <= 0:
        return None
    factor_scale = max(int(total_factors), 1) / calibration_factors
    month_scale = max(int(total_months), 1) / calibration_months
    return float(calibration_seconds) * factor_scale * month_scale * max(int(horizons), 1)


def _is_finite(value: Any) -> bool:
    if value is None:
        return False
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(parsed)
