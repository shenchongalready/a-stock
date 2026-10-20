"""Pure TTM reconstruction helpers for accumulated A-share statements.

The input rows are expected to be PIT-filtered by the caller
(``ann_date <= as_of``). This module performs no database, HTTP, settings, or
clock reads; it only reconstructs flow fields from already provided periods.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from typing import Any, Iterable, Mapping, Sequence

from src.utils.coercion import to_float_tv as _to_float


FUNDAMENTAL_PERIOD_LIMIT = 9
FLOW_FIELDS: tuple[str, ...] = (
    "revenue",
    "oper_cost",
    "sga_expense",
    "depr_fa_coga_dpba",
    "n_cashflow_act",
    "free_cashflow",
    "n_income_attr_p",
    "operating_profit",
)


def rebuild_ttm_flows(
    periods: Mapping[str, Mapping[str, Any]],
    *,
    anchor_period: str | date,
) -> dict[str, Any]:
    """Return TTM flow values anchored on ``anchor_period``.

    For interim reports the formula is:
    ``TTM_t = FY_(year-1) + YTD_t - YTD_(year-1 same month/day)``.
    For fiscal-year reports (12-31), the TTM value is the fiscal-year YTD value
    itself, improving coverage without requiring a previous fiscal-year row.
    """

    anchor = _date_value(anchor_period)
    if anchor is None:
        return {
            "anchor_period": None,
            "period_basis": "ttm",
            "status": "insufficient",
            "flows": {field: _insufficient(field, missing=["invalid_anchor_period"]) for field in FLOW_FIELDS},
            "missing": list(FLOW_FIELDS),
        }

    anchor_key = anchor.isoformat()
    previous_fy_key = f"{anchor.year - 1}-12-31"
    previous_same_key = _same_period_previous_year(anchor)
    is_fiscal_year = anchor.month == 12 and anchor.day == 31
    flow_results: dict[str, dict[str, Any]] = {}
    for field in FLOW_FIELDS:
        flow_results[field] = _rebuild_field(
            periods=periods,
            field=field,
            anchor_key=anchor_key,
            previous_fy_key=previous_fy_key,
            previous_same_key=previous_same_key,
            is_fiscal_year=is_fiscal_year,
        )
    missing = [field for field, result in flow_results.items() if result["status"] != "ok"]
    return {
        "anchor_period": anchor_key,
        "period_basis": "ttm",
        "status": "ok" if not missing else "partial",
        "formula": "FY_previous_year + YTD_anchor - YTD_previous_same_period",
        "fiscal_year_anchor": is_fiscal_year,
        "source_periods": {
            "anchor": anchor_key,
            "previous_fy": None if is_fiscal_year else previous_fy_key,
            "previous_same_period": None if is_fiscal_year else previous_same_key,
        },
        "flows": flow_results,
        "missing": missing,
    }


def strict_previous_year_period(value: str | date | None) -> str | None:
    """Return the prior natural-year period, rejecting leap-day substitution."""

    period = _date_value(value)
    if period is None:
        return None
    return _same_period_previous_year(period)


def canonical_period(value: str | date | None) -> str | None:
    """Return an exact calendar ``YYYY-MM-DD`` period or ``None``."""

    period = _date_value(value)
    return period.isoformat() if period is not None else None


def ttm_yoy(
    periods: Mapping[str, Mapping[str, Any]],
    *,
    anchor_period: str | date,
    field: str,
) -> dict[str, Any]:
    """Compare two reconstructed TTM values at exact natural-year anchors."""

    anchor = _date_value(anchor_period)
    previous_key = strict_previous_year_period(anchor)
    current_detail = rebuild_ttm_flows(periods, anchor_period=anchor_period)
    previous_detail = rebuild_ttm_flows(periods, anchor_period=previous_key) if previous_key else None
    current = _detail_flow_value(current_detail, field)
    previous = _detail_flow_value(previous_detail, field)
    growth = None
    if current is not None and previous not in (None, 0):
        growth = (current - previous) / previous
    missing: list[str] = []
    if current is None:
        missing.append("missing_current_ttm")
    if previous is None:
        missing.append("missing_previous_ttm")
    elif previous == 0:
        missing.append("zero_previous_ttm")
    return {
        "status": "ok" if growth is not None else "insufficient",
        "period_basis": "ttm_yoy",
        "current_period": anchor.isoformat() if anchor else None,
        "previous_period": previous_key,
        "current": current,
        "previous": previous,
        "growth": growth,
        "missing": missing,
        "source_periods": {
            "current": (current_detail or {}).get("source_periods"),
            "previous": (previous_detail or {}).get("source_periods"),
        },
    }


def ttm_history(
    periods: Mapping[str, Mapping[str, Any]],
    *,
    field: str,
    anchors: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Build period-labelled TTM observations without adjacent-period fallback."""

    ordered = list(anchors) if anchors is not None else sorted(periods, reverse=True)
    result: list[dict[str, Any]] = []
    for anchor in ordered[:FUNDAMENTAL_PERIOD_LIMIT]:
        detail = rebuild_ttm_flows(periods, anchor_period=anchor)
        result.append(
            {
                "period": anchor,
                "value": _detail_flow_value(detail, field),
                "status": "ok" if _detail_flow_value(detail, field) is not None else "insufficient",
                "source_periods": detail.get("source_periods"),
            }
        )
    return result


def unique_period_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    limit: int = FUNDAMENTAL_PERIOD_LIMIT,
) -> list[dict[str, Any]]:
    """Keep the first (already PIT/vintage ordered) row per valid period."""

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for source in rows:
        period = _date_value(source.get("end_date"))
        if period is None:
            continue
        key = period.isoformat()
        if key in seen:
            continue
        seen.add(key)
        result.append(dict(source))
        if len(result) >= max(int(limit), 1):
            break
    return result


def cmra_cumulative_path(
    excess_returns: Sequence[float] | Iterable[float],
    *,
    month_count: int = 12,
    sessions_per_month: int = 21,
    min_samples: int = 42,
) -> float | None:
    """CNE5 CMRA from cumulative monthly excess-return paths."""

    finite: list[float] = []
    for raw in excess_returns:
        value = _to_float(raw)
        if value is not None and math.isfinite(value):
            finite.append(value)
    if len(finite) < max(int(min_samples), 1):
        return None
    months = max(int(month_count), 1)
    sessions = max(int(sessions_per_month), 1)
    series = finite[-months * sessions :]
    bucket_returns: list[float] = []
    for index in range(months):
        end = len(series) - sessions * index
        start = max(0, end - sessions)
        if end <= 0:
            break
        bucket = series[start:end]
        if bucket:
            bucket_returns.append(sum(bucket))
    if len(bucket_returns) < 2:
        return None
    cumulative: list[float] = []
    running = 0.0
    for bucket_return in bucket_returns:
        running += bucket_return
        cumulative.append(running)
    return max(cumulative) - min(cumulative)


def _rebuild_field(
    *,
    periods: Mapping[str, Mapping[str, Any]],
    field: str,
    anchor_key: str,
    previous_fy_key: str,
    previous_same_key: str | None,
    is_fiscal_year: bool,
) -> dict[str, Any]:
    anchor_row = periods.get(anchor_key)
    anchor_value = _flow_value(anchor_row, field) if anchor_row is not None else None
    if is_fiscal_year:
        if anchor_value is None:
            return _insufficient(field, missing=["missing_anchor_value"], source_periods={"anchor": anchor_key})
        return _ok(field, anchor_value, source_periods={"anchor": anchor_key})

    previous_fy_row = periods.get(previous_fy_key)
    previous_same_row = periods.get(previous_same_key or "")
    missing: list[str] = []
    if anchor_row is None:
        missing.append("missing_anchor_period")
    if previous_fy_row is None:
        missing.append("missing_previous_fy_period")
    if previous_same_key is None or previous_same_row is None:
        missing.append("missing_previous_same_period")
    previous_fy_value = _flow_value(previous_fy_row, field) if previous_fy_row is not None else None
    previous_same_value = _flow_value(previous_same_row, field) if previous_same_row is not None else None
    if anchor_value is None:
        missing.append("missing_anchor_value")
    if previous_fy_value is None:
        missing.append("missing_previous_fy_value")
    if previous_same_value is None:
        missing.append("missing_previous_same_value")
    source_periods = {"anchor": anchor_key, "previous_fy": previous_fy_key, "previous_same_period": previous_same_key}
    if missing:
        return _insufficient(field, missing=missing, source_periods=source_periods)
    return _ok(field, previous_fy_value + anchor_value - previous_same_value, source_periods=source_periods)


def _flow_value(row: Mapping[str, Any] | None, field: str) -> float | None:
    if row is None:
        return None
    if field == "revenue":
        return _first(row, "revenue", "total_revenue")
    if field == "oper_cost":
        return _first(row, "oper_cost", "total_oper_cost")
    if field == "sga_expense":
        direct = _first(row, "sga_expense", "selling_general_admin_expense", "sg_and_a")
        if direct is not None:
            return direct
        sell = _first(row, "sell_exp", "selling_expense")
        admin = _first(row, "admin_exp", "admin_expense")
        if sell is None or admin is None:
            return None
        return sell + admin
    if field == "depr_fa_coga_dpba":
        return _first(row, "depr_fa_coga_dpba", "depreciation", "depr_exp")
    if field == "n_cashflow_act":
        return _first(row, "n_cashflow_act", "operating_cash_flow", "cfo")
    if field == "free_cashflow":
        return _first(row, "free_cashflow", "fcf")
    if field == "n_income_attr_p":
        return _first(row, "n_income_attr_p", "n_income", "net_income")
    if field == "operating_profit":
        return _first(row, "operating_profit", "operate_profit", "total_profit", "ebit")
    raise ValueError(f"unsupported flow field: {field}")


def _detail_flow_value(detail: Mapping[str, Any] | None, field: str) -> float | None:
    item = ((detail or {}).get("flows") or {}).get(field)
    if not isinstance(item, Mapping) or item.get("status") != "ok":
        return None
    return _to_float(item.get("value"))


def _ok(field: str, value: float, *, source_periods: dict[str, str | None]) -> dict[str, Any]:
    return {
        "field": field,
        "value": value,
        "status": "ok",
        "missing": [],
        "source_periods": source_periods,
    }


def _insufficient(field: str, *, missing: list[str], source_periods: dict[str, str | None] | None = None) -> dict[str, Any]:
    return {
        "field": field,
        "value": None,
        "status": "insufficient",
        "missing": missing,
        "source_periods": source_periods or {},
    }


def _first(row: Mapping[str, Any], *keys: str) -> float | None:
    for key in keys:
        value = _to_float(row.get(key))
        if value is not None and math.isfinite(value):
            return value
    return None


def _date_value(value: str | date | None) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        return None
    text = str(value)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) is None:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _same_period_previous_year(anchor: date) -> str | None:
    try:
        return anchor.replace(year=anchor.year - 1).isoformat()
    except ValueError:
        return None
