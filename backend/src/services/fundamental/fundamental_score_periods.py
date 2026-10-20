"""Period selection helpers for academic fundamental scoring."""

from __future__ import annotations

from typing import Any

from src.quant.fundamental_ttm import rebuild_ttm_flows
from src.utils.dates import flexible_date_value as _date_value


def score_input_for_periods(periods: dict[str, dict[str, Any]], ordered_periods: list[str]) -> dict[str, Any]:
    return _ttm_score_input(periods, ordered_periods)


def _ttm_score_input(periods: dict[str, dict[str, Any]], ordered_periods: list[str]) -> dict[str, Any]:
    current_period = ordered_periods[0] if ordered_periods else None
    current: dict[str, Any] = {}
    current_ttm: dict[str, Any] | None = None
    if current_period:
        current, current_ttm = _effective_ttm_row(periods, current_period)
    previous_period = _same_period_previous_year(current_period, periods) if current_period else None
    previous: dict[str, Any] = {}
    previous_ttm: dict[str, Any] | None = None
    if previous_period:
        previous, previous_ttm = _effective_ttm_row(periods, previous_period)
    return {
        "current_period": current_period,
        "previous_period": previous_period,
        "current": current,
        "previous": previous,
        "ttm_flows": {"current": current_ttm, "previous": previous_ttm},
    }


def _effective_ttm_row(periods: dict[str, dict[str, Any]], period: str) -> tuple[dict[str, Any], dict[str, Any]]:
    detail = rebuild_ttm_flows(periods, anchor_period=period)
    row = dict(periods.get(period) or {})
    _clear_ttm_flow_aliases(row)
    flow_values = {
        field: item.get("value")
        for field, item in (detail.get("flows") or {}).items()
        if isinstance(item, dict) and item.get("status") == "ok"
    }
    _overlay_ttm_flow_aliases(row, flow_values)
    row["_period_basis"] = "ttm"
    row["_ttm_flows"] = detail
    return row, detail


def _overlay_ttm_flow_aliases(row: dict[str, Any], flows: dict[str, Any]) -> None:
    for field, aliases in _TTM_FLOW_ALIASES.items():
        value = flows.get(field)
        if value is None:
            continue
        for alias in aliases:
            row[alias] = value


def _clear_ttm_flow_aliases(row: dict[str, Any]) -> None:
    for aliases in _TTM_CLEAR_ALIASES.values():
        for alias in aliases:
            row[alias] = None


_TTM_FLOW_ALIASES = {
        "revenue": ("revenue", "total_revenue"),
        "oper_cost": ("oper_cost", "total_oper_cost"),
        "sga_expense": ("sga_expense",),
        "depr_fa_coga_dpba": ("depreciation", "depr_fa_coga_dpba", "depr_exp"),
        "n_cashflow_act": ("operating_cash_flow", "n_cashflow_act", "cfo"),
        "n_income_attr_p": ("net_income", "n_income_attr_p", "n_income"),
        "operating_profit": ("operating_profit", "operate_profit", "total_profit", "ebit"),
    }

_TTM_CLEAR_ALIASES = {
    **_TTM_FLOW_ALIASES,
    "sga_expense": (
        "sga_expense",
        "selling_general_admin_expense",
        "sg_and_a",
        "sell_exp",
        "selling_expense",
        "admin_exp",
        "admin_expense",
    ),
}


def _same_period_previous_year(current_period: str | None, periods: dict[str, dict[str, Any]]) -> str | None:
    current_date = _date_value(current_period)
    if current_date is None:
        return None
    try:
        target = current_date.replace(year=current_date.year - 1).isoformat()
    except ValueError:
        return None
    return target if target in periods else None
