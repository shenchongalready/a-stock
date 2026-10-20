"""阶段7：个股分析工作流。"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime
from statistics import mean
from typing import Any, Callable

from src.services.shared.ts_code import code_to_ts_code
from src.domain.schemas import LLMChatRequest
from src.config import decision_thresholds as thresholds
from src.infrastructure.llm_client import LLMClientError
from src.repositories.fundamental_store import FundamentalStore
from src.services.shared.confidence_engine import SOURCE_PROFILES
from src.services.llm.llm_service import chat as llm_chat
from src.services.ops.announcement_parser_service import ensure_report_announcement_insights, list_announcement_insights
from src.services.event_query_service import list_event_impacts
from src.services.news_service import list_news
from src.services.report.report_service import find_existing_report_by_business_key, save_report
from src.services.report.report_structure_service import (
    build_stock_report_sections_from_llm,
    stock_report_required_titles,
)
from src.services.stock.stock_metadata_service import (
    get_stock_metadata,
    list_stock_metadata_by_industry,
    resolve_stock_metadata,
)
from src.utils.coercion import parse_json as _parse_json_field
from src.utils.coercion import to_float as _to_float

logger = logging.getLogger(__name__)
_FUNDAMENTAL_STORE = FundamentalStore()


StockAnalysisState = dict[str, Any]

STOCK_LLM_REQUIRED_SECTIONS = stock_report_required_titles()
STOCK_LLM_MIN_SECTION_CHARS = 12
_PLACEHOLDER_VALUES = {"", "N/A", "NA", "NULL", "NONE", "无", "暂无", "未知", "不适用"}
_REFUSAL_MARKERS = ("无法", "不能", "拒绝", "抱歉", "sorry", "cannot", "can't", "unable")


def _source_priority_case(alias: str = "n") -> str:
    cases = " ".join(
        f"WHEN '{source}' THEN {int(profile['priority'])}"
        for source, profile in SOURCE_PROFILES.items()
    )
    return f"CASE {alias}.source {cases} ELSE 10 END"

def _source_tier_from_priority(priority: object) -> str:
    try:
        value = int(priority or 0)
    except (TypeError, ValueError):
        value = 0
    if value >= thresholds.STOCK_ANALYSIS_SOURCE_TIER_ANNOUNCEMENT_PRIORITY:
        return "announcement"
    if value >= thresholds.STOCK_ANALYSIS_SOURCE_TIER_STOCK_NEWS_PRIORITY:
        return "stock_news"
    if value >= thresholds.STOCK_ANALYSIS_SOURCE_TIER_MARKET_SIGNAL_PRIORITY:
        return "market_signal"
    if value >= thresholds.STOCK_ANALYSIS_SOURCE_TIER_HOT_LIST_PRIORITY:
        return "hot_list"
    if value >= thresholds.STOCK_ANALYSIS_SOURCE_TIER_GLOBAL_NEWS_PRIORITY:
        return "global_news"
    return "unknown"

def _infer_ts_code(code: str) -> str:
    return code_to_ts_code(code)  # ST-2 案 B:委托 shared(修盲 9→SH·补 5 基金段)

def _resolve_ts_code(raw_code: str) -> str:
    inferred = _infer_ts_code(raw_code)
    metadata = resolve_stock_metadata(raw_code) or resolve_stock_metadata(inferred)
    return str(metadata.get("ts_code") or inferred) if metadata else inferred

def _by_end_date(rows: list[dict[str, Any]]) -> dict[Any, dict[str, Any]]:
    return {r.get("end_date"): r for r in rows if r.get("end_date") is not None}

def _pct(numerator: Any, denominator: Any) -> float | None:
    a = _to_float(numerator)
    b = _to_float(denominator)
    if a is None or b in (None, 0):
        return None
    return a / b * 100

def _pct_change(current: Any, previous: Any) -> float | None:
    cur = _to_float(current)
    prev = _to_float(previous)
    if cur is None or prev in (None, 0):
        return None
    return (cur - prev) / prev * 100

def _round_or_none(value: Any, digits: int = 2) -> float | None:
    numeric = _to_float(value)
    return round(numeric, digits) if numeric is not None else None

def _quote_price(quote: dict[str, Any] | None) -> float | None:
    if not isinstance(quote, dict) or quote.get("status") != "OK":
        return None
    price = _to_float((quote or {}).get("price"))
    if price is None or price <= 0:
        return None
    return price

def _price_source_label(value: Any) -> str:
    mapping = {
        "realtime": "实时行情",
        "daily_close": "日线收盘",
        "stored": "本地缓存",
    }
    return mapping.get(str(value or ""), str(value or "未知"))

def _safe_context(name: str, fn, *args, **kwargs) -> dict[str, Any]:
    try:
        return {"ok": True, "data": fn(*args, **kwargs)}
    except Exception as exc:  # noqa: BLE001
        logger.warning("stock_analysis context %s failed: %s", name, exc)
        return {"ok": False, "error": str(exc)[:200]}

def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except Exception:
        return None

def _build_corporate_action_context(
    capital_data: dict[str, Any] | None,
    adjusted_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    dividend = ((capital_data or {}).get("dividend_history") or {})
    summary = dividend.get("summary") or {}
    items = dividend.get("items") or []
    today = date.today()
    actions: list[dict[str, Any]] = []
    recent_or_upcoming: list[dict[str, Any]] = []

    for item in items[:20]:
        ex_date = item.get("ex_dividend_date")
        parsed = _parse_date(ex_date)
        action = {
            "report_date": item.get("report_date"),
            "ex_dividend_date": ex_date,
            "cash_dividend": item.get("cash_dividend"),
            "bonus_ratio": item.get("bonus_ratio"),
            "transfer_ratio": item.get("transfer_ratio"),
            "progress": item.get("progress"),
            "plan": item.get("plan"),
        }
        actions.append(action)
        if parsed is not None and abs((today - parsed).days) <= 180:
            recent_or_upcoming.append(action)

    has_price_adjustment_risk = any(
        a.get("cash_dividend") not in (None, 0)
        or a.get("bonus_ratio") not in (None, 0)
        or a.get("transfer_ratio") not in (None, 0)
        for a in recent_or_upcoming
    )
    adjusted = bool((adjusted_data or {}).get("adjusted"))
    missing_adj = int((adjusted_data or {}).get("missing_factor_count") or 0)
    if has_price_adjustment_risk and adjusted:
        note = (
            "近 180 天存在分红/送转/除权记录；本次 MA、涨跌幅、回撤优先使用前复权价格序列，"
            "但仍需关注除权日附近的成交量和实时价偏离。"
        )
    elif has_price_adjustment_risk:
        note = (
            "近 180 天存在分红/送转/除权记录；本地缺少可用复权因子，均线、涨跌幅和回撤可能被除权跳空扭曲。"
        )
    elif adjusted:
        note = "未发现近 180 天分红/送转/除权明显干扰；技术指标已按前复权价格序列计算。"
    else:
        note = "未发现近 180 天分红/送转/除权明显干扰；本地缺少复权因子，长期收益率仍需谨慎解读。"
    return {
        "summary": summary,
        "latest_actions": actions[:5],
        "recent_or_upcoming": recent_or_upcoming[:5],
        "has_price_adjustment_risk": has_price_adjustment_risk,
        "price_adjusted": adjusted,
        "missing_adj_factor_count": missing_adj,
        "price_adjustment_note": note,
    }

def _derive_financials_from_statements(
    income_rows: list[dict[str, Any]],
    balance_rows: list[dict[str, Any]],
    cashflow_rows: list[dict[str, Any]],
    limit: int = 12,
) -> list[dict[str, Any]]:
    incomes = _by_end_date(income_rows)
    balances = _by_end_date(balance_rows)
    cashflows = _by_end_date(cashflow_rows)
    dates = sorted(set(incomes) | set(balances) | set(cashflows), reverse=True)
    out: list[dict[str, Any]] = []
    for end_date in dates[:limit]:
        inc = incomes.get(end_date) or {}
        bal = balances.get(end_date) or {}
        cf = cashflows.get(end_date) or {}
        revenue = _to_float(inc.get("revenue")) or _to_float(inc.get("total_revenue"))
        net_profit = _to_float(inc.get("n_income_attr_p")) or _to_float(inc.get("n_income"))
        equity = _to_float(bal.get("total_hldr_eqy_inc_min_int"))
        total_assets = _to_float(bal.get("total_assets"))
        total_liab = _to_float(bal.get("total_liab"))
        out.append(
            {
                "end_date": end_date,
                "ann_date": inc.get("ann_date") or bal.get("ann_date") or cf.get("ann_date"),
                "report_type": inc.get("report_type") or bal.get("report_type") or cf.get("report_type"),
                "total_revenue": revenue,
                "n_income_attr_p": net_profit,
                "roe": _pct(net_profit, equity),
                "netprofit_margin": _pct(net_profit, revenue),
                "debt_to_assets": _pct(total_liab, total_assets),
                "total_assets": total_assets,
                "total_liab": total_liab,
                "equity": equity,
                "n_cashflow_act": _to_float(cf.get("n_cashflow_act")),
                "free_cashflow": _to_float(cf.get("free_cashflow")),
                "source": "statements",
            }
        )
    return out

__all__ = [name for name in globals() if not name.startswith("__")]
