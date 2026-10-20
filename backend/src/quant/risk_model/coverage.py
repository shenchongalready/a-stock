from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Mapping

from src.config import risk_model_config as cfg
from src.repositories import pit_data_repository
from src.utils.coercion import to_float


def factor_exposure_coverage_report(
    exposure_rows: Iterable[Mapping[str, Any]],
    *,
    as_of: date | str | None = None,
    style_factors: Iterable[str] = cfg.RISK_MODEL_CNE5_STYLE_FACTORS,
    stable_threshold: float = cfg.RISK_MODEL_COVERAGE_STABLE_THRESHOLD,
    stable_days: int = cfg.RISK_MODEL_COVERAGE_STABLE_DAYS,
) -> dict[str, Any]:
    """Measure PIT exposure coverage by style factor from persisted rows."""
    if not 0 <= stable_threshold <= 1:
        raise ValueError("stable_threshold must be between 0 and 1")
    if stable_days <= 0:
        raise ValueError("stable_days must be > 0")
    factors = tuple(style_factors)
    cutoff = _date_value(as_of) if as_of is not None else None
    rows = _normalize_rows(exposure_rows, cutoff=cutoff, factors=factors)
    if cutoff is None:
        cutoff = max((row["trade_date"] for row in rows), default=None)
    universe_by_date: dict[date, set[str]] = {}
    factor_codes_by_date: dict[tuple[date, str], set[str]] = {}
    for row in rows:
        trade_date = row["trade_date"]
        code = row["ts_code"]
        factor = row["factor"]
        universe_by_date.setdefault(trade_date, set()).add(code)
        factor_codes_by_date.setdefault((trade_date, factor), set()).add(code)
    dates = sorted(universe_by_date)
    factor_reports = {
        factor: _factor_report(
            factor,
            dates=dates,
            universe_by_date=universe_by_date,
            factor_codes_by_date=factor_codes_by_date,
            stable_threshold=stable_threshold,
            stable_days=stable_days,
        )
        for factor in factors
    }
    return {
        "status": "ok" if dates else "insufficient_data",
        "as_of": cutoff.isoformat() if cutoff else None,
        "pit": "uses persisted factor_exposures with trade_date <= as_of",
        "config": {
            "stable_threshold": float(stable_threshold),
            "stable_days": int(stable_days),
            "style_factors": list(factors),
            "universe_definition": "daily union of ts_code with any selected style exposure row",
        },
        "date_count": len(dates),
        "factors": factor_reports,
    }


def _factor_report(
    factor: str,
    *,
    dates: list[date],
    universe_by_date: dict[date, set[str]],
    factor_codes_by_date: dict[tuple[date, str], set[str]],
    stable_threshold: float,
    stable_days: int,
) -> dict[str, Any]:
    daily: list[dict[str, Any]] = []
    for trade_date in dates:
        universe = universe_by_date.get(trade_date, set())
        codes = factor_codes_by_date.get((trade_date, factor), set())
        universe_count = len(universe)
        covered_count = len(codes)
        ratio = (covered_count / universe_count) if universe_count else None
        daily.append(
            {
                "trade_date": trade_date.isoformat(),
                "universe_count": universe_count,
                "covered_count": covered_count,
                "coverage_ratio": ratio,
                "status": "ok" if ratio is not None else "insufficient",
            }
        )
    start_date = _available_start(daily, stable_threshold=stable_threshold, stable_days=stable_days)
    return {
        "status": "ok" if start_date is not None else "insufficient",
        "available_start_date": start_date,
        "daily": daily,
        "monthly": _monthly_last(daily),
        "diagnostics": {
            "observed_days": len(daily),
            "stable_threshold": float(stable_threshold),
            "stable_days": int(stable_days),
            "reason": None if start_date is not None else "coverage_never_stably_crossed_threshold",
        },
    }


def _available_start(
    daily: list[dict[str, Any]],
    *,
    stable_threshold: float,
    stable_days: int,
) -> str | None:
    streak = 0
    streak_start: str | None = None
    for row in daily:
        ratio = row.get("coverage_ratio")
        if ratio is not None and float(ratio) >= stable_threshold:
            if streak == 0:
                streak_start = str(row["trade_date"])
            streak += 1
            if streak >= stable_days:
                return streak_start
        else:
            streak = 0
            streak_start = None
    return None


def _monthly_last(daily: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_month: dict[str, dict[str, Any]] = {}
    for row in daily:
        month = str(row["trade_date"])[:7]
        by_month[month] = row
    return [{**row, "month": month} for month, row in sorted(by_month.items())]


def _normalize_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    cutoff: date | None,
    factors: tuple[str, ...],
) -> list[dict[str, Any]]:
    allowed = set(factors)
    out: list[dict[str, Any]] = []
    for row in rows:
        trade_date = _date_value(row.get("trade_date"))
        factor = _style_name(row.get("factor"), allowed=allowed)
        code = str(row.get("ts_code") or "").upper()
        value = to_float(row.get("value"))
        if trade_date is None or factor is None or not code or value is None:
            continue
        if cutoff is not None and trade_date > cutoff:
            continue
        out.append({"trade_date": trade_date, "ts_code": code, "factor": factor})
    return sorted(out, key=lambda item: (item["trade_date"], item["factor"], item["ts_code"]))


def _style_name(value: Any, *, allowed: set[str]) -> str | None:
    raw = str(value or "")
    if raw.startswith("style:"):
        raw = raw.removeprefix("style:")
    return raw if raw in allowed else None


def _date_value(value: Any) -> date | None:
    return pit_data_repository.date_value(value)
