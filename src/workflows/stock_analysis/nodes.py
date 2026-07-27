from __future__ import annotations

from src.workflows.stock_analysis.common import *  # noqa: F403

def load_stock_node(state: StockAnalysisState) -> StockAnalysisState:
    ts_code = _resolve_ts_code(state["ts_code"])
    basic = get_stock_metadata(ts_code)
    from src.services.market.market_data_service import list_daily_basic, list_daily_quotes
    from src.services.providers.tencent_quote_service import fetch_realtime_quote
    from src.services.market.price_adjustment_service import load_adjusted_quotes

    quotes = list_daily_quotes(ts_code, limit=60)
    daily_basic = list_daily_basic(ts_code, limit=60)
    realtime_quote = _safe_context("realtime_quote", fetch_realtime_quote, ts_code)
    adjusted_quotes = _safe_context("adjusted_quotes", load_adjusted_quotes, ts_code, limit=260, mode="qfq")
    state["ts_code"] = ts_code
    state["stock_basic"] = basic
    state["quotes"] = quotes
    state["adjusted_quotes"] = adjusted_quotes
    state["daily_basic"] = daily_basic
    state["realtime_quote"] = realtime_quote
    return state

def load_financial_data_node(state: StockAnalysisState) -> StockAnalysisState:
    ts_code = state["ts_code"]
    rows = _FUNDAMENTAL_STORE.list_financial_indicators(ts_code=ts_code, limit=12)
    income_rows = _FUNDAMENTAL_STORE.list_income_statements(ts_code=ts_code, limit=12)
    balance_rows = _FUNDAMENTAL_STORE.list_balance_sheets(ts_code=ts_code, limit=12)
    cashflow_rows = _FUNDAMENTAL_STORE.list_cashflow_statements(ts_code=ts_code, limit=12)
    state["financial_indicators"] = rows
    state["income_statements"] = income_rows
    state["balance_sheets"] = balance_rows
    state["cashflow_statements"] = cashflow_rows
    state["financials"] = rows or _derive_financials_from_statements(income_rows, balance_rows, cashflow_rows)
    return state

def calculate_indicators_node(state: StockAnalysisState) -> StockAnalysisState:
    from src.services.market.price_adjustment_service import complete_qfq_rows

    quotes = state.get("quotes") or []
    adjusted = state.get("adjusted_quotes") or {}
    adjusted_data = adjusted.get("data") if adjusted.get("ok") else {}
    adjusted_rows, qfq_meta = complete_qfq_rows(adjusted_data or {})
    closes = [_to_float(q.get("close_adj")) for q in adjusted_rows if q.get("close_adj") is not None]
    closes = [c for c in closes if c is not None]
    closes_chrono = closes  # load_adjusted_quotes guarantees chronological rows
    raw_latest_close = _to_float((quotes[0] if quotes else {}).get("close"))
    indicators: dict[str, Any] = {
        "samples": len(closes),
        "latest_close": closes_chrono[-1] if closes_chrono else None,
        "ma5": mean(closes_chrono[-5:]) if len(closes_chrono) >= 5 else None,
        "ma20": mean(closes_chrono[-20:]) if len(closes_chrono) >= 20 else None,
        "ma60": mean(closes_chrono[-60:]) if len(closes_chrono) >= 60 else None,
        "price_adjust_mode": "qfq",
        "price_adjusted": not qfq_meta["degraded"],
        "adj_factor_samples": (adjusted_data or {}).get("adj_factor_samples"),
        "degraded": qfq_meta["degraded"],
        "degrade_reasons": qfq_meta["degrade_reasons"],
        "price_adjustment_meta": qfq_meta,
    }
    if indicators["ma5"] and indicators["ma20"]:
        indicators["ma5_vs_ma20"] = "ABOVE" if indicators["ma5"] >= indicators["ma20"] else "BELOW"
    if indicators["ma20"] and indicators["ma60"]:
        indicators["ma20_vs_ma60"] = "ABOVE" if indicators["ma20"] >= indicators["ma60"] else "BELOW"

    realtime = state.get("realtime_quote") or {}
    quote = realtime.get("data") if realtime.get("ok") else None
    quote_price = _quote_price(quote)
    indicators["current_price"] = quote_price or raw_latest_close or indicators["latest_close"]
    indicators["price_source"] = "realtime" if quote_price is not None else "daily_close"
    indicators["quote_time"] = (quote or {}).get("quote_time") if quote_price is not None else None
    indicators["realtime_pct_chg"] = _to_float((quote or {}).get("pct_chg")) if quote_price is not None else None

    daily_basic = state.get("daily_basic") or []
    if daily_basic:
        last = daily_basic[0]
        indicators["pe_ttm"] = _to_float(last.get("pe_ttm"))
        indicators["pb"] = _to_float(last.get("pb"))
        indicators["turnover_rate"] = _to_float(last.get("turnover_rate"))
        indicators["total_mv"] = _to_float(last.get("total_mv"))

    state["indicators"] = indicators
    if qfq_meta["degraded"]:
        reason = (qfq_meta["degrade_reasons"] or [{}])[0].get("reason") or "前复权行情不可用"
        state.setdefault("_degraded_nodes", {})["CalculateIndicatorsNode"] = reason
    return state

def compare_industry_node(state: StockAnalysisState) -> StockAnalysisState:
    basic = state.get("stock_basic") or {}
    industry = basic.get("industry")
    if not industry:
        state["industry_peers"] = []
        return state
    peer_metadata = list_stock_metadata_by_industry(str(industry), limit=100)
    peer_names = {str(row["ts_code"]): row.get("name") for row in peer_metadata}
    peer_codes = list(peer_names)
    if not peer_codes:
        state["industry_peers"] = []
        return state
    from src.repositories.timescale_store import TimescaleHistoricalStore

    # 修复车 SF-2:DB 失败不再节点内裸吞成 []——上抛让 engine(resilient)记 trace ok=False +
    # missing,「行业对比失败」可见、不与「确无同业」混同;下游 prompt/runner 均 get() 容忍缺键
    peers = TimescaleHistoricalStore().latest_daily_basic_for_codes(ts_codes=peer_codes, limit=10)
    for peer in peers:
        peer["name"] = peer_names.get(str(peer.get("ts_code"))) or peer.get("ts_code")
    state["industry_peers"] = peers
    return state

def detect_fundamental_risks_node(state: StockAnalysisState) -> StockAnalysisState:
    financials = state.get("financials") or []
    risks: list[str] = []
    if not financials:
        risks.append("缺少财务指标数据，无法评估基本面风险")
        state["fundamental_risks"] = risks
        return state

    latest = financials[0]
    roe = _to_float(latest.get("roe"))
    debt = _to_float(latest.get("debt_to_assets"))
    gpm = _to_float(latest.get("grossprofit_margin"))
    npm = _to_float(latest.get("netprofit_margin"))

    if roe is not None and roe < thresholds.STOCK_ANALYSIS_ROE_RISK_CUTOFF:
        risks.append(f"ROE 偏低: {roe}")
    if debt is not None and debt > thresholds.STOCK_ANALYSIS_DEBT_RISK_CUTOFF:
        risks.append(f"资产负债率偏高: {debt}")
    if gpm is not None and gpm < thresholds.STOCK_ANALYSIS_GROSS_MARGIN_RISK_CUTOFF:
        risks.append(f"毛利率偏低: {gpm}")
    if npm is not None and npm < thresholds.STOCK_ANALYSIS_NET_MARGIN_RISK_CUTOFF:
        risks.append(f"净利率为负: {npm}")
    # 趋势
    roe_series = [_to_float(r.get("roe")) for r in financials[:5] if _to_float(r.get("roe")) is not None]
    if len(roe_series) >= 3 and roe_series[0] is not None and roe_series[-1] is not None and roe_series[0] < roe_series[-1]:
        risks.append("近几期 ROE 呈下行趋势")

    state["fundamental_risks"] = risks
    return state

__all__ = ['load_stock_node', 'load_financial_data_node', 'calculate_indicators_node', 'compare_industry_node', 'detect_fundamental_risks_node']
