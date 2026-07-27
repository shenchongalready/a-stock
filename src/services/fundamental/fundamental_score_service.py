"""PIT academic fundamental scoring service.

Piotroski F-Score, Altman Z'' and Beneish M-Score are grounded academic
formulas. This service only orchestrates PIT financial statement loading and
transparent missing-data reporting; it does not impute unavailable variables.
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from statistics import mean
from typing import Any

from src.quant.fundamental_scores import (
    ALTMAN_SOURCE,
    BENEISH_SOURCE,
    PIOTROSKI_SOURCE,
    altman_z_score,
    beneish_m_score,
    piotroski_f_score,
)
from src.repositories.fundamental_store import FundamentalStore
from src.quant.fundamental_ttm import FUNDAMENTAL_PERIOD_LIMIT
from src.services.fundamental.fundamental_score_periods import score_input_for_periods
from src.utils.dates import flexible_date_value as _date_value
from src.utils.dates import shanghai_business_date


def compute_academic_fundamental_scores(
    ts_code: str,
    *,
    as_of_date: date | str | None = None,
    store: FundamentalStore | None = None,
) -> dict[str, Any]:
    """Load already-announced statements and compute F/Z/M scores.

    ``FundamentalStore`` enforces ``ann_date <= as_of_date``. Passing the
    as-of date through this boundary is the PIT guard for historical scoring.
    """

    repo = store or FundamentalStore()
    as_of = _date_value(as_of_date) if as_of_date is not None else shanghai_business_date()
    if as_of is None:
        raise ValueError("invalid as_of_date")
    code = ts_code.upper()
    return compute_academic_fundamental_scores_from_rows(
        ts_code=code,
        as_of_date=as_of,
        financial_indicators=repo.list_financial_indicators(ts_code=code, limit=FUNDAMENTAL_PERIOD_LIMIT, as_of_date=as_of),
        income_statements=repo.list_income_statements(ts_code=code, limit=FUNDAMENTAL_PERIOD_LIMIT, as_of_date=as_of),
        balance_sheets=repo.list_balance_sheets(ts_code=code, limit=FUNDAMENTAL_PERIOD_LIMIT, as_of_date=as_of),
        cashflow_statements=repo.list_cashflow_statements(ts_code=code, limit=FUNDAMENTAL_PERIOD_LIMIT, as_of_date=as_of),
    )


def compute_academic_fundamental_scores_from_rows(
    *,
    ts_code: str | None = None,
    as_of_date: date | str | None = None,
    financial_indicators: Sequence[dict[str, Any]] | None = None,
    income_statements: Sequence[dict[str, Any]] | None = None,
    balance_sheets: Sequence[dict[str, Any]] | None = None,
    cashflow_statements: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute academic scores from already PIT-filtered statement rows."""

    periods = _merged_periods(
        financial_indicators=financial_indicators or [],
        income_statements=income_statements or [],
        balance_sheets=balance_sheets or [],
        cashflow_statements=cashflow_statements or [],
    )
    ordered_periods = sorted(periods, reverse=True)[:FUNDAMENTAL_PERIOD_LIMIT]
    periods = {period: periods[period] for period in ordered_periods}
    score_input = score_input_for_periods(periods, ordered_periods)
    current_period = score_input["current_period"]
    previous_period = score_input["previous_period"]
    current = score_input["current"]
    previous = score_input["previous"]

    piotroski = piotroski_f_score(current, previous)
    altman = altman_z_score(current)
    beneish = beneish_m_score(current, previous) if previous_period else _insufficient_beneish(_missing_yoy_reason(current_period, previous_period))
    evidence = {
        "period_basis": "ttm",
        "current_period": current_period,
        "previous_period": previous_period,
        "source_periods": score_input.get("ttm_flows"),
    }
    for score in (piotroski, altman, beneish):
        score.update(evidence)
    factor_score = _academic_factor_score(piotroski=piotroski, altman=altman, beneish=beneish)
    risk_signals = _risk_signals(altman=altman, beneish=beneish)
    coverage = [
        min(max(int(piotroski.get("available_components") or 0), 0), 9) / 9,
        min(max(int(altman.get("available_components") or 0), 0), 4) / 4,
        min(max(int(beneish.get("available_components") or 0), 0), 8) / 8,
    ]
    result = {
        "ts_code": ts_code.upper() if ts_code else None,
        "as_of_date": str(_date_value(as_of_date) or shanghai_business_date()),
        "current_period": current_period,
        "previous_period": previous_period,
        "periods_available": ordered_periods,
        "scores": {
            "piotroski_f_score": piotroski,
            "altman_z_score": altman,
            "beneish_m_score": beneish,
        },
        "factor_score": factor_score,
        "confidence": round(mean(coverage), 4),
        "risk_signals": risk_signals,
        "sources": [PIOTROSKI_SOURCE, ALTMAN_SOURCE, BENEISH_SOURCE],
    }
    result["period_basis"] = "ttm"
    result["ttm_flows"] = score_input.get("ttm_flows") or {}
    return result


def _missing_yoy_reason(current_period: str | None, previous_period: str | None) -> str:
    if current_period is None:
        return "missing_current_period"
    if previous_period is None:
        return f"missing_same_period_previous_year:{current_period}"
    return "missing_same_period_previous_year"


def _insufficient_piotroski(reason: str) -> dict[str, Any]:
    return {
        "score": None,
        "max_score": 9,
        "available_components": 0,
        "components": {},
        "missing": [reason],
        "status": "insufficient_data",
        "source": PIOTROSKI_SOURCE,
    }


def _insufficient_beneish(reason: str) -> dict[str, Any]:
    return {
        "m": None,
        "flag": None,
        "status": "insufficient_data",
        "available_components": 0,
        "max_components": 8,
        "components": {},
        "missing": [reason],
        "source": BENEISH_SOURCE,
    }


def _merged_periods(
    *,
    financial_indicators: Sequence[dict[str, Any]],
    income_statements: Sequence[dict[str, Any]],
    balance_sheets: Sequence[dict[str, Any]],
    cashflow_statements: Sequence[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    periods: dict[str, dict[str, Any]] = {}
    for source, rows in (
        ("financial_indicators", financial_indicators),
        ("income_statements", income_statements),
        ("balance_sheets", balance_sheets),
        ("cashflow_statements", cashflow_statements),
    ):
        seen_source_periods: set[str] = set()
        for row in rows:
            parsed_period = _date_value(row.get("end_date"))
            if parsed_period is None:
                continue
            period = parsed_period.isoformat()
            if period in seen_source_periods:
                continue
            seen_source_periods.add(period)
            merged = periods.setdefault(period, {"end_date": period, "_statement_sources": []})
            merged.update(row)
            sources = set(merged.get("_statement_sources") or [])
            sources.add(source)
            merged["_statement_sources"] = sorted(sources)
    return periods


def _academic_factor_score(*, piotroski: dict[str, Any], altman: dict[str, Any], beneish: dict[str, Any]) -> float | None:
    pieces = [
        _piotroski_score(piotroski),
        _altman_factor_score(altman),
        _beneish_factor_score(beneish),
    ]
    present = [value for value in pieces if value is not None]
    return round(mean(present), 2) if present else None


def _piotroski_score(result: dict[str, Any]) -> float | None:
    if result.get("status") != "ok" or result.get("available_components") != 9:
        return None
    return round((float(result.get("score") or 0) / 9.0) * 100, 2)


def _altman_factor_score(result: dict[str, Any]) -> float | None:
    zone = result.get("zone")
    if zone == "safe":
        return 85.0
    if zone == "grey":
        return 55.0
    if zone == "distress":
        return 15.0
    return None


def _beneish_factor_score(result: dict[str, Any]) -> float | None:
    if result.get("status") != "ok":
        return None
    return 20.0 if result.get("flag") is True else 80.0


def _risk_signals(*, altman: dict[str, Any], beneish: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "key": "altman_distress",
            "active": altman.get("zone") == "distress" if altman.get("zone") is not None else None,
            "severity": "HIGH" if altman.get("zone") == "distress" else "LOW" if altman.get("zone") else None,
            "source": ALTMAN_SOURCE,
            "missing": altman.get("missing") or [],
            "evidence": {"z": altman.get("z"), "zone": altman.get("zone")},
        },
        {
            "key": "beneish_accounting_risk",
            "active": None,
            "severity": "LOW" if beneish.get("status") == "ok" else None,
            "confidence": "low" if beneish.get("status") == "ok" else None,
            "signal_type": "continuous_accounting_risk_diagnostic",
            "source": BENEISH_SOURCE,
            "missing": beneish.get("missing") or [],
            "evidence": {
                "m": beneish.get("m"),
                "status": beneish.get("status"),
                "threshold_references": beneish.get("threshold_references") or [],
                "validation": {
                    "validated_for_a_share": False,
                    "confidence": "low",
                    "audit_path": (
                        "resources/governance/"
                        "beneish-ashare-validation-20260623140953.md"
                    ),
                    "interpretation": "continuous_cautionary_signal_not_manipulation_label",
                },
            },
        },
    ]
