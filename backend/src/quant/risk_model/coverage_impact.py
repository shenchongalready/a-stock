from __future__ import annotations

from datetime import date
from typing import Any, Iterable, Mapping

from src.config import risk_model_config as cfg
from src.quant.risk_model.risk import FACTOR_COVARIANCE_MIN_COMPLETE_OBSERVATIONS
from src.repositories import pit_data_repository


def factor_covariance_degradation_cross_reference(
    coverage_report: Mapping[str, Any],
    degraded_days: Iterable[Mapping[str, Any]],
    *,
    required_complete_observations: int = FACTOR_COVARIANCE_MIN_COMPLETE_OBSERVATIONS,
) -> dict[str, Any]:
    """Cross-reference covariance degradation days with late-start factor coverage."""
    if required_complete_observations <= 0:
        raise ValueError("required_complete_observations must be > 0")
    config = coverage_report.get("config") or {}
    factors = tuple(config.get("style_factors") or coverage_report.get("factors", {}).keys())
    threshold = float(config.get("stable_threshold", cfg.RISK_MODEL_COVERAGE_STABLE_THRESHOLD))
    factor_reports = coverage_report.get("factors") or {}
    availability = _covariance_availability(
        factor_reports,
        factors=factors,
        threshold=threshold,
        required_complete_observations=required_complete_observations,
    )
    rows: list[dict[str, Any]] = []
    summary = {"benign_late_start_degradation": 0, "other_degradation": 0}
    for degraded in degraded_days:
        trade_date = _date_value(degraded.get("trade_date"))
        if trade_date is None:
            continue
        candidates = _degraded_factor_candidates(
            degraded,
            factors=set(factors),
            required_complete_observations=required_complete_observations,
        )
        trigger_details = [
            _trigger_detail(factor, trade_date, availability[factor], factor_reports.get(factor, {}))
            for factor in candidates
            if _is_unavailable_on(trade_date, availability[factor].get("covariance_available_start_date"))
        ]
        classification = "benign_late_start_degradation" if trigger_details else "other_degradation"
        summary[classification] += 1
        rows.append(
            {
                "trade_date": trade_date.isoformat(),
                "classification": classification,
                "triggering_factors": [item["factor"] for item in trigger_details],
                "trigger_details": trigger_details,
                "reason": degraded.get("reason"),
                "covariance_written": degraded.get("covariance_written"),
            }
        )
    return {
        "status": "ok" if rows else "insufficient_data",
        "pit": coverage_report.get("pit", "uses persisted factor_exposures with trade_date <= as_of"),
        "config": {
            "coverage_threshold": threshold,
            "required_complete_observations": int(required_complete_observations),
        },
        "factor_covariance_available_start": availability,
        "degradation_cross_reference": rows,
        "summary": summary,
    }


def _covariance_availability(
    factor_reports: Mapping[str, Any],
    *,
    factors: tuple[str, ...],
    threshold: float,
    required_complete_observations: int,
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for factor in factors:
        report = factor_reports.get(factor) or {}
        covariance_start = _available_end(
            list(report.get("daily") or []),
            stable_threshold=threshold,
            stable_days=required_complete_observations,
        )
        out[factor] = {
            "coverage_available_start_date": report.get("available_start_date"),
            "covariance_available_start_date": covariance_start,
            "required_complete_observations": int(required_complete_observations),
            "status": "ok" if covariance_start else "insufficient",
        }
    return out


def _available_end(daily: list[dict[str, Any]], *, stable_threshold: float, stable_days: int) -> str | None:
    streak = 0
    for row in daily:
        ratio = row.get("coverage_ratio")
        if ratio is not None and float(ratio) >= stable_threshold:
            streak += 1
            if streak >= stable_days:
                return str(row["trade_date"])
        else:
            streak = 0
    return None


def _degraded_factor_candidates(
    row: Mapping[str, Any],
    *,
    factors: set[str],
    required_complete_observations: int,
) -> list[str]:
    counts = row.get("factor_history_counts")
    if isinstance(counts, Mapping):
        return sorted(
            factor
            for raw, count in counts.items()
            if (factor := _style_name(raw, allowed=factors)) is not None and int(count or 0) < required_complete_observations
        )
    for key in ("triggering_factors", "incomplete_factors", "factors"):
        values = row.get(key)
        if isinstance(values, (list, tuple, set)):
            return sorted({factor for raw in values if (factor := _style_name(raw, allowed=factors)) is not None})
    return sorted(factors)


def _trigger_detail(
    factor: str,
    trade_date: date,
    availability: Mapping[str, Any],
    factor_report: Mapping[str, Any],
) -> dict[str, Any]:
    daily = _coverage_on_date(factor_report.get("daily") or [], trade_date)
    return {
        "factor": factor,
        "coverage_available_start_date": availability.get("coverage_available_start_date"),
        "covariance_available_start_date": availability.get("covariance_available_start_date"),
        "coverage_ratio_on_day": daily.get("coverage_ratio") if daily else None,
        "covered_count_on_day": daily.get("covered_count") if daily else 0,
        "classification_reason": "factor_covariance_history_not_yet_available",
    }


def _coverage_on_date(daily: list[dict[str, Any]], trade_date: date) -> dict[str, Any] | None:
    target = trade_date.isoformat()
    for row in daily:
        if row.get("trade_date") == target:
            return row
    return None


def _is_unavailable_on(trade_date: date, available_start: Any) -> bool:
    start = _date_value(available_start)
    return start is None or trade_date < start


def _style_name(value: Any, *, allowed: set[str]) -> str | None:
    raw = str(value or "")
    if raw.startswith("style:"):
        raw = raw.removeprefix("style:")
    return raw if raw in allowed else None


def _date_value(value: Any) -> date | None:
    return pit_data_repository.date_value(value)
