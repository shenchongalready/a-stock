"""估值服务（PEG / PE 消化年数 / 30x 锚点）。

基于本地市场数据层的 daily_basic + income_statements 表，
不引入外部 HTTP，给 StockPage 估值卡 + 盘前/盘后 / 个股报告作为投研素材。

核心指标
========
1. PEG = PE_TTM / (净利润同比增速 %)
   - 同比增速从 income_statements.n_income_attr_p / n_income 推算
   - PEG ≤ 1：被低估区；1~2：合理；> 2：偏贵
2. PE 消化年数（years_to_target）
   - 假设业绩按当前 g% 复合增长，多少年后 PE 自然降到目标 PE（默认 30x）
   - years = log(PE_current / PE_target) / log(1 + g)
   - g <= 0 或 PE_current <= PE_target → None
3. 30x 锚点（anchor_30x）
   - 以 30x 为成长股合理估值上限，输出当前 PE 相对 30x 的偏离 %
   - deviation_pct = (PE_current - 30) / 30 * 100
4. 估值标签（verdict）：
   - PE_TTM <= 0 → "亏损公司"
   - PEG <= 1 → "GARP 区" / "低估"
   - PEG <= 2 → "合理"
   - PEG > 2 → "偏贵"
   - 无法判断时 → "数据不足"
"""
from __future__ import annotations

import logging
import math
import re
from datetime import date, datetime
from typing import Any

from src.services.shared.ts_code import code_to_ts_code
from src.repositories.fundamental_store import FundamentalStore
from src.services.market.market_data_service import list_daily_basic
from src.services.stock.stock_metadata_service import resolve_stock_metadata
from src.quant.fundamental_ttm import (
    FUNDAMENTAL_PERIOD_LIMIT,
    rebuild_ttm_flows,
    strict_previous_year_period,
)
from src.utils.dates import flexible_date_value, shanghai_business_date

logger = logging.getLogger(__name__)
_FUNDAMENTAL_STORE = FundamentalStore()


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        v = float(value)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    except Exception:
        return None


def _infer_ts_code(code: str) -> str:
    # ST-2 案 B:委托 shared——旧无 BJ 变体开始补 BJ(4/8/920)、盲 9→SH 修;喂 _resolve 前的
    # 预推断·库回填仍兜底
    return code_to_ts_code(code)


def _resolve_ts_code(ts_code: str) -> str:
    inferred = _infer_ts_code(ts_code)
    if not inferred:
        return inferred
    row = resolve_stock_metadata(inferred) or resolve_stock_metadata(inferred.split(".")[0])
    return str(row.get("ts_code") or inferred) if row else inferred


def _latest_pe_ttm(ts_code: str) -> tuple[float | None, str | None]:
    """从 Timescale-first daily_basic 取最新一行的 pe_ttm + trade_date。"""
    for row in list_daily_basic(ts_code, limit=30):
        pe_ttm = _to_float(row.get("pe_ttm"))
        if pe_ttm is not None:
            return pe_ttm, str(row.get("trade_date") or "")
    return None, None


def _valuation_as_of_date(as_of_date: date | str | None) -> date:
    if as_of_date is None:
        return shanghai_business_date()
    parsed = flexible_date_value(as_of_date)
    if parsed is None:
        raise ValueError("invalid as_of_date")
    return parsed


def _net_profit_growth(
    ts_code: str,
    periods: int = FUNDAMENTAL_PERIOD_LIMIT,
    *,
    as_of_date: date | str | None = None,
) -> tuple[float | None, list[dict[str, Any]]]:
    """从 income_statements 推算归母净利润同比增速 %。

    用最近一期与上年同月同日分别重建 TTM，避免累计 YTD 或相邻期间误作同比。
    income_statements 列：ts_code / end_date / report_type / total_revenue / revenue
                         / operate_profit / total_profit / n_income / n_income_attr_p
    """
    growth, rows, _provenance = _net_profit_growth_detail(
        ts_code,
        periods=periods,
        as_of_date=as_of_date,
    )
    return growth, rows


def _net_profit_growth_detail(
    ts_code: str,
    *,
    periods: int = FUNDAMENTAL_PERIOD_LIMIT,
    as_of_date: date | str | None = None,
) -> tuple[float | None, list[dict[str, Any]], dict[str, Any]]:
    effective_as_of = _valuation_as_of_date(as_of_date)
    rows = [
        {
            "end_date": row.get("end_date"),
            "n_income_attr_p": row.get("n_income_attr_p"),
            "n_income": row.get("n_income"),
            "total_revenue": row.get("total_revenue"),
        }
        for row in _FUNDAMENTAL_STORE.list_income_statements(
            ts_code=ts_code,
            limit=FUNDAMENTAL_PERIOD_LIMIT,
            as_of_date=effective_as_of,
        )
    ]
    anchor_raw = str(rows[0].get("end_date") or "") if rows else ""
    anchor = anchor_raw if re.fullmatch(r"\d{4}-\d{2}-\d{2}", anchor_raw) else ""
    previous_period = strict_previous_year_period(anchor)
    provenance = {
        "status": "insufficient",
        "period_basis": "ttm_yoy",
        "current_period": anchor or None,
        "base_period": previous_period,
        "reason_code": (
            "missing_current_ttm"
            if not rows
            else "invalid_period"
            if not anchor or previous_period is None
            else "missing_current_ttm"
        ),
    }
    periods_by_date = {
        str(row.get("end_date") or ""): row
        for row in rows
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(row.get("end_date") or ""))
    }
    if not anchor or previous_period is None:
        return None, rows, provenance
    current = _ttm_net_profit(periods_by_date, anchor)
    previous = _ttm_net_profit(periods_by_date, previous_period)
    if current is None:
        provenance["reason_code"] = "missing_current_ttm"
        return None, rows, provenance
    if previous is None:
        provenance["reason_code"] = "missing_previous_ttm"
        return None, rows, provenance
    if previous <= 0:
        provenance.update(status="not_comparable", reason_code="non_positive_previous_ttm")
        return None, rows, provenance
    provenance.update(status="ok", reason_code="ok")
    return (current - previous) / previous * 100, rows, provenance


def _ttm_net_profit(periods: dict[str, dict[str, Any]], anchor: str) -> float | None:
    item = (rebuild_ttm_flows(periods, anchor_period=anchor).get("flows") or {}).get("n_income_attr_p")
    if not isinstance(item, dict) or item.get("status") != "ok":
        return None
    return _to_float(item.get("value"))


# ---------------------------------------------------------------------------
# 公共 API
# ---------------------------------------------------------------------------


PE_ANCHOR = 30.0
"""30x 锚点：成长股合理估值上限。可在调用方覆盖。"""


def analyze_valuation(
    ts_code: str,
    *,
    pe_anchor: float = PE_ANCHOR,
    as_of_date: date | str | None = None,
) -> dict[str, Any]:
    """对单只股票输出估值评估字典。

    输出字段：
      ts_code, latest_trade_date, pe_ttm, growth_pct, peg,
      pe_anchor, anchor_deviation_pct, years_to_anchor,
      verdict, reason, samples
    """
    effective_as_of = _valuation_as_of_date(as_of_date)
    resolved_ts_code = _resolve_ts_code(ts_code)
    pe_ttm, latest_date = _latest_pe_ttm(resolved_ts_code)
    growth, fin_rows, growth_provenance = _net_profit_growth_detail(
        resolved_ts_code,
        as_of_date=effective_as_of,
    )

    result: dict[str, Any] = {
        "ts_code": resolved_ts_code,
        "latest_trade_date": latest_date,
        "pe_ttm": pe_ttm,
        "growth_pct": growth,
        "growth_provenance": growth_provenance,
        "peg": None,
        "pe_anchor": pe_anchor,
        "anchor_deviation_pct": None,
        "years_to_anchor": None,
        "verdict": "数据不足",
        "reason": [],
        "samples": len(fin_rows),
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }

    reasons: list[str] = result["reason"]

    # 30x 锚点偏离
    if pe_ttm is not None and pe_anchor > 0:
        result["anchor_deviation_pct"] = (pe_ttm - pe_anchor) / pe_anchor * 100

    # PE_TTM ≤ 0 → 亏损
    if pe_ttm is None:
        reasons.append("缺少 PE TTM 数据，请先在「市场数据」回填 daily_basic")
        return result
    if pe_ttm <= 0:
        result["verdict"] = "亏损公司"
        reasons.append(f"当前 PE={pe_ttm:.2f}，公司处于亏损状态，PE 估值法不适用")
        return result

    # 增速 -> PEG
    if growth is not None and growth > 0:
        peg = pe_ttm / growth
        result["peg"] = peg
        if peg <= 1.0:
            result["verdict"] = "GARP 区（低估）"
            reasons.append(f"PEG={peg:.2f} ≤ 1，估值低于增速，性价比高")
        elif peg <= 2.0:
            result["verdict"] = "合理"
            reasons.append(f"PEG={peg:.2f} 在 1~2 之间，估值与增速基本匹配")
        else:
            result["verdict"] = "偏贵"
            reasons.append(f"PEG={peg:.2f} > 2，估值已显著透支未来增速")
    elif growth is not None and growth <= 0:
        result["verdict"] = "增速转负"
        reasons.append(f"净利润同比 {growth:.1f}%，业绩转负，PEG 失效")
    else:
        reasons.append("缺少业绩同比增速，请先同步财报")

    # PE 消化年数（仅当 PE > 锚点 且 g > 0 时有意义）
    if pe_ttm > pe_anchor and growth is not None and growth > 0:
        try:
            years = math.log(pe_ttm / pe_anchor) / math.log(1 + growth / 100)
            result["years_to_anchor"] = years
            reasons.append(
                f"按当前 +{growth:.1f}% 增速，PE 将在 ~{years:.1f} 年后被业绩消化到 {pe_anchor:.0f}x"
            )
        except (ValueError, ZeroDivisionError):
            pass
    elif pe_ttm <= pe_anchor:
        result["years_to_anchor"] = 0.0
        reasons.append(f"当前 PE={pe_ttm:.2f} 已低于 {pe_anchor:.0f}x 锚点，无需业绩消化")

    return result


def analyze_holdings_valuation(
    ts_codes: list[str],
    *,
    as_of_date: date | str | None = None,
) -> dict[str, Any]:
    """批量评估持仓的估值，返回单条 details + 聚合 summary。"""
    effective_as_of = _valuation_as_of_date(as_of_date)
    details: list[dict[str, Any]] = []
    for code in ts_codes:
        try:
            details.append(analyze_valuation(code, as_of_date=effective_as_of))
        except Exception as exc:  # noqa: BLE001
            logger.exception("valuation %s failed", code)
            details.append({"ts_code": code, "verdict": "ERROR", "reason": [str(exc)[:120]]})

    # summary：按 verdict 计数 + Top expensive / Top cheap
    counter: dict[str, int] = {}
    for d in details:
        v = d.get("verdict") or "UNKNOWN"
        counter[v] = counter.get(v, 0) + 1
    sorted_pe = sorted(
        [d for d in details if isinstance(d.get("pe_ttm"), (int, float)) and d["pe_ttm"] > 0],
        key=lambda d: d.get("pe_ttm") or 0,
    )
    return {
        "details": details,
        "summary": {
            "verdict_counts": counter,
            "cheapest": sorted_pe[:5],
            "most_expensive": sorted_pe[-5:][::-1],
        },
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }
