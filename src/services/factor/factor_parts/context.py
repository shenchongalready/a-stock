"""个股上下文装载 + 财报/报表指标（GFS-R3 拆分，逐字搬自 factor_service）。热路径。

_load_stock_context 是 patch-seam 名（test 经 factor_service._load_stock_context monkeypatch）：
经本 part re-export 到 facade，唯一调用方 compute 在 facade 读 re-export 的可 patch 名 → seam 成立。
"""
from __future__ import annotations

from datetime import date, datetime

from src.quant.fundamental_ttm import (
    FUNDAMENTAL_PERIOD_LIMIT,
    canonical_period,
    rebuild_ttm_flows,
    ttm_yoy,
)
from src.services.factor.factor_parts.common import *  # noqa: F401,F403
from src.services.factor.factor_parts.primitives import *  # noqa: F401,F403
from src.utils.dates import shanghai_business_date


def _shanghai_fundamental_date(now_utc: datetime | None = None) -> date:
    """Compatibility alias for the shared PIT boundary."""

    return shanghai_business_date(now_utc=now_utc)


def _load_stock_context(ts_code: str, *, as_of_date: date | None = None) -> dict[str, Any]:
    fundamental_as_of = as_of_date or _shanghai_fundamental_date()
    daily_basic_rows = list_daily_basic(ts_code, limit=1)
    raw_quotes = list_daily_quotes(ts_code, limit=260)
    basic = get_stock_metadata(ts_code) or {}
    financial_rows = _FUNDAMENTAL_STORE.list_financial_indicators(
        ts_code=ts_code,
        limit=FUNDAMENTAL_PERIOD_LIMIT,
        as_of_date=fundamental_as_of,
    )
    financial = (financial_rows or [{}])[0]
    incomes = _FUNDAMENTAL_STORE.list_income_statements(
        ts_code=ts_code,
        limit=FUNDAMENTAL_PERIOD_LIMIT,
        as_of_date=fundamental_as_of,
    )
    balances = _FUNDAMENTAL_STORE.list_balance_sheets(
        ts_code=ts_code,
        limit=FUNDAMENTAL_PERIOD_LIMIT,
        as_of_date=fundamental_as_of,
    )
    cashflows = _FUNDAMENTAL_STORE.list_cashflow_statements(
        ts_code=ts_code,
        limit=FUNDAMENTAL_PERIOD_LIMIT,
        as_of_date=fundamental_as_of,
    )
    recent_impacts = list_event_impacts(ts_code=ts_code, limit=10)
    adjusted_quotes = load_adjusted_quotes(ts_code, limit=260, mode="qfq")
    return {
        "basic": basic,
        "daily_basic": daily_basic_rows[0] if daily_basic_rows else {},
        "quotes": adjusted_quotes.get("rows") or list(reversed(raw_quotes)),
        "price_adjustment": adjusted_quotes,
        "financial": financial,
        "incomes": incomes,
        "balances": balances,
        "cashflows": cashflows,
        "recent_impacts": recent_impacts,
        "_fundamental_as_of_date": fundamental_as_of,
    }


def _latest_by_period(rows: list[dict[str, Any]], end_date: str | None) -> dict[str, Any]:
    if not rows or end_date is None:
        return {}
    for row in rows:
        if canonical_period(row.get("end_date")) == end_date:
            return row
    return {}


def _latest_legal_period(*sources: list[dict[str, Any]]) -> str | None:
    periods = {
        period
        for rows in sources
        for row in rows
        if (period := canonical_period(row.get("end_date"))) is not None
    }
    return max(periods) if periods else None


def _pct(numerator: Any, denominator: Any) -> float | None:
    top = _to_float(numerator)
    bottom = _to_float(denominator)
    if top is None or bottom in (None, 0):
        return None
    return top / bottom * 100


def _financial_ytd_annualization_factor(end_date: str | None) -> float:
    """Annualize YTD flow metrics from standard A-share reporting dates."""
    value = str(end_date or "")[:10]
    if len(value) < 10:
        return 1.0
    month_day = value[5:10]
    if month_day <= "03-31":
        return 4.0
    if month_day <= "06-30":
        return 2.0
    if month_day <= "09-30":
        return 4.0 / 3.0
    return 1.0


def _annualize_financial_flow(value: Any, end_date: str | None) -> float | None:
    numeric = _to_float(value)
    if numeric is None:
        return None
    return numeric * _financial_ytd_annualization_factor(end_date)


def _statement_metrics(
    financial: dict[str, Any],
    incomes: list[dict[str, Any]],
    balances: list[dict[str, Any]],
    cashflows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Derive fallback fundamental metrics from the three statements.

    financial_indicators remains the preferred source. Statement-level metrics
    keep portfolio factors usable when the raw statements are present but the
    derivative indicator table is incomplete.
    """
    period = _latest_legal_period(
        [financial] if financial else [],
        incomes,
        balances,
        cashflows,
    )
    financial_at_anchor = (
        financial
        if period is not None and canonical_period(financial.get("end_date")) == period
        else {}
    )
    latest_income = _latest_by_period(incomes, period)
    balance = _latest_by_period(balances, period)
    cashflow = _latest_by_period(cashflows, period)

    statement_periods = _merged_statement_periods(incomes, balances, cashflows)
    ttm = rebuild_ttm_flows(statement_periods, anchor_period=period) if period else {}
    flow_values = {
        key: _to_float(item.get("value"))
        for key, item in (ttm.get("flows") or {}).items()
        if isinstance(item, dict) and item.get("status") == "ok"
    }
    revenue = flow_values.get("revenue")
    net_profit = flow_values.get("n_income_attr_p")
    equity = _to_float(balance.get("total_hldr_eqy_inc_min_int"))
    assets = _to_float(balance.get("total_assets"))
    liabilities = _to_float(balance.get("total_liab"))
    ocf = flow_values.get("n_cashflow_act")
    fcf = flow_values.get("free_cashflow")

    raw_roe = _first_present(financial_at_anchor.get("roe"), _pct(net_profit, equity))
    raw_ocfps = _to_float(financial_at_anchor.get("ocfps"))
    quality = {
        "end_date": period,
        "period_basis": "ttm",
        "ttm_source_periods": ttm.get("source_periods"),
        "roe_raw": raw_roe,
        "roe": raw_roe,
        "grossprofit_margin": _to_float(financial_at_anchor.get("grossprofit_margin")),
        "netprofit_margin": _first_present(
            financial_at_anchor.get("netprofit_margin"),
            _pct(net_profit, revenue),
        ),
        "ocfps_raw": raw_ocfps,
        "ocfps": raw_ocfps,
        "ocf_to_profit": _pct(ocf, net_profit),
        "free_cashflow_margin": _pct(fcf, revenue),
        "source": "financial_indicators" if financial_at_anchor else "derived_from_statements",
    }
    leverage = {
        "debt_to_assets": _first_present(
            financial_at_anchor.get("debt_to_assets"),
            _pct(liabilities, assets),
        ),
        "current_ratio": _to_float(financial_at_anchor.get("current_ratio")),
        "quick_ratio": _to_float(financial_at_anchor.get("quick_ratio")),
        "source": "financial_indicators" if financial_at_anchor else "derived_from_balance_sheet",
    }
    diagnostics = {
        "quality": _fundamental_diagnostics(
            preferred_table="financial_indicators",
            fallback_tables=["income_statements", "balance_sheets", "cashflow_statements"],
            present={
                "financial_indicators": bool(financial_at_anchor),
                "income_statements": bool(latest_income),
                "balance_sheets": bool(balance),
                "cashflow_statements": bool(cashflow),
            },
            unresolved=[
                label
                for label, value in {
                    "ROE": quality["roe"],
                    "毛利率": quality["grossprofit_margin"],
                    "净利率": quality["netprofit_margin"],
                    "经营现金流/净利润": quality["ocf_to_profit"],
                    "自由现金流率": quality["free_cashflow_margin"],
                }.items()
                if value is None
            ],
        ),
        "leverage": _fundamental_diagnostics(
            preferred_table="financial_indicators",
            fallback_tables=["balance_sheets"],
            present={
                "financial_indicators": bool(financial_at_anchor),
                "balance_sheets": bool(balance),
            },
            unresolved=[
                label
                for label, value in {
                    "资产负债率": leverage["debt_to_assets"],
                    "流动比率": leverage["current_ratio"],
                    "速动比率": leverage["quick_ratio"],
                }.items()
                if value is None
            ],
        ),
    }
    return {"quality": quality, "leverage": leverage, "diagnostics": diagnostics}


def _fundamental_diagnostics(
    *,
    preferred_table: str,
    fallback_tables: list[str],
    present: dict[str, bool],
    unresolved: list[str],
) -> dict[str, Any]:
    missing_tables = [table for table, ok in present.items() if not ok]
    used_fallbacks = [table for table in fallback_tables if present.get(table)]
    if not unresolved:
        reason = "指标已覆盖。"
    elif used_fallbacks:
        reason = "已用三大报表推导部分指标，仍缺：" + "、".join(unresolved[:5])
    elif present.get(preferred_table):
        reason = "衍生指标表存在，但关键字段为空：" + "、".join(unresolved[:5])
    else:
        reason = "缺少可推导数据表：" + "、".join(missing_tables[:5])
    return {
        "preferred_table": preferred_table,
        "fallback_tables": fallback_tables,
        "used_fallback_tables": used_fallbacks,
        "missing_tables": missing_tables,
        "unresolved_fields": unresolved,
        "reason": reason,
    }


def _income_growth(incomes: list[dict[str, Any]]) -> dict[str, float | None]:
    out = {"revenue_yoy": None, "net_profit_yoy": None, "method": None}
    if not incomes:
        return out
    periods = _merged_statement_periods(incomes, [], [])
    anchor = _latest_legal_period(incomes) or ""
    revenue = ttm_yoy(periods, anchor_period=anchor, field="revenue")
    net_profit = ttm_yoy(periods, anchor_period=anchor, field="n_income_attr_p")
    out["revenue_yoy"] = _ratio_to_pct(revenue.get("growth"))
    out["net_profit_yoy"] = _ratio_to_pct(net_profit.get("growth"))
    if out["revenue_yoy"] is not None or out["net_profit_yoy"] is not None:
        out["method"] = "ttm_yoy"
    out["current_end_date"] = anchor or None
    out["base_end_date"] = revenue.get("previous_period") or net_profit.get("previous_period")
    out["source_periods"] = {
        "revenue": revenue.get("source_periods"),
        "net_profit": net_profit.get("source_periods"),
    }
    return out


def _merged_statement_periods(
    incomes: list[dict[str, Any]],
    balances: list[dict[str, Any]],
    cashflows: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    periods: dict[str, dict[str, Any]] = {}
    for rows in (incomes, balances, cashflows):
        for source in rows[:FUNDAMENTAL_PERIOD_LIMIT]:
            period = canonical_period(source.get("end_date"))
            if period is None:
                continue
            periods.setdefault(period, {"end_date": period}).update(source)
    return periods


def _ratio_to_pct(value: Any) -> float | None:
    numeric = _to_float(value)
    return numeric * 100 if numeric is not None else None



__all__ = [
    "_shanghai_fundamental_date", "_load_stock_context", "_latest_by_period", "_latest_legal_period",
    "_pct", "_financial_ytd_annualization_factor",
    "_annualize_financial_flow", "_statement_metrics", "_fundamental_diagnostics", "_income_growth",
    "_merged_statement_periods",
]
