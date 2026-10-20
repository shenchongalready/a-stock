from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from src.services.stock.analytics_service import analyze_valuation_percentile
from src.services.factor.factor_history_summary_service import get_factor_history_summary
from src.services.factor.factor_service import compute_factor_snapshot
from src.services.market.fund_flow_unified_service import fetch_historical_daily_fund_flow, fetch_realtime_fund_flow
from src.services.market.market_regime_service import compute_market_regime
from src.services.stock.research_conclusion_service import stock_research_conclusions
from src.services.stock.stock_data_quality_service import stock_data_quality
from src.services.stock.technical_service import detect_signals
from src.services.providers.tencent_quote_service import fetch_realtime_quote
from src.services.account.valuation_service import analyze_valuation
from src.utils.coercion import to_float_loose as _to_float


def stock_report_input_snapshot(
    ts_code: str,
    *,
    include_research: bool = True,
    include_live_flows: bool = False,
    data_quality: dict[str, Any] | None = None,
    factors: dict[str, Any] | None = None,
    stock_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    code = ts_code.upper()
    # task#14:调用方(report_readiness)若已算 data_quality/factors(_safe 包裹的 {ok,data} 形）则传入复用,
    # 免在此重算（各省 1 次 stock_data_quality / compute_factor_snapshot）。未传 → 照旧;factors 未传时
    # compute 走 stock_context 切片（批量预取复用,与单股 _load_stock_context byte 等价 = ③-2 护栏）。
    data_quality = data_quality if data_quality is not None else _safe("data_quality", stock_data_quality, code)
    realtime_quote = _safe("realtime_quote", fetch_realtime_quote, code)
    valuation = _safe("valuation", analyze_valuation, code)
    valuation_percentile = _safe("valuation_percentile", analyze_valuation_percentile, ts_code=code, window_days=1095)
    technical = _safe("technical_signals", detect_signals, code, 250)
    factors = factors if factors is not None else _safe("factor_snapshot", compute_factor_snapshot, ts_code=code, include_external=False, stock_context=stock_context)
    factor_history = _safe(
        "factor_history_summary",
        get_factor_history_summary,
        ts_code=code,
        factors=["composite_score", "valuation", "liquidity", "momentum", "data_quality"],
        windows=(365, 1095),
        horizon_days=20,
        min_samples_per_date=50,
        compute_effectiveness_on_miss=False,
    )
    regime = _safe("market_regime", compute_market_regime)
    if include_live_flows:
        realtime_fund_flow = _safe("realtime_fund_flow", fetch_realtime_fund_flow, code, klt=1, limit=0)
        historical_fund_flow = _safe(
            "historical_fund_flow",
            fetch_historical_daily_fund_flow,
            code,
            start_date=date.today() - timedelta(days=45),
            end_date=date.today(),
            limit=20,
        )
    else:
        realtime_fund_flow = {"ok": False, "error": "disabled"}
        historical_fund_flow = {"ok": False, "error": "disabled"}
    research = _safe("research_conclusions", stock_research_conclusions, code) if include_research else {"ok": False, "error": "disabled"}
    return {
        "ts_code": code,
        "data_quality": data_quality,
        "inputs": {
            "realtime_quote": realtime_quote,
            "valuation": valuation,
            "valuation_percentile": valuation_percentile,
            "technical": technical,
            "factors": factors,
            "factor_history_summary": factor_history,
            "market_regime": regime,
            "realtime_fund_flow": realtime_fund_flow,
            "historical_fund_flow": historical_fund_flow,
            "research_conclusions": research,
        },
        "summary": _summary(
            data_quality,
            realtime_quote,
            technical,
            factors,
            factor_history,
            research,
            realtime_fund_flow,
            historical_fund_flow,
        ),
    }


def _safe(name: str, fn, *args, **kwargs) -> dict[str, Any]:
    try:
        return {"ok": True, "data": fn(*args, **kwargs)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "name": name, "error": str(exc)[:300]}


def _summary(
    data_quality: dict[str, Any],
    realtime_quote: dict[str, Any],
    technical: dict[str, Any],
    factors: dict[str, Any],
    factor_history: dict[str, Any],
    research: dict[str, Any],
    realtime_fund_flow: dict[str, Any],
    historical_fund_flow: dict[str, Any],
) -> dict[str, Any]:
    quality = data_quality.get("data") if data_quality.get("ok") else {}
    quote = realtime_quote.get("data") if realtime_quote.get("ok") else {}
    technical_data = technical.get("data") if technical.get("ok") else {}
    technical_data = technical_data if isinstance(technical_data, dict) else {}
    factor_data = factors.get("data") if factors.get("ok") else {}
    factor_history_data = factor_history.get("data") if factor_history.get("ok") else {}
    research_data = research.get("data") if research.get("ok") else {}
    factor_research = (research_data.get("factor_research") or {}) if isinstance(research_data, dict) else {}
    event_research = (research_data.get("event_research") or {}) if isinstance(research_data, dict) else {}
    realtime_flow_data = realtime_fund_flow.get("data") if realtime_fund_flow.get("ok") else {}
    historical_flow_data = historical_fund_flow.get("data") if historical_fund_flow.get("ok") else {}
    realtime_latest = (realtime_flow_data.get("latest") or {}) if isinstance(realtime_flow_data, dict) else {}
    historical_summary = (historical_flow_data.get("summary") or {}) if isinstance(historical_flow_data, dict) else {}
    quote_price = _to_float(quote.get("price")) if isinstance(quote, dict) else None
    live_quote = isinstance(quote, dict) and quote.get("status") == "OK" and quote_price is not None and quote_price > 0
    return {
        "data_quality_grade": quality.get("grade"),
        "data_quality_score": quality.get("score"),
        "current_price": quote.get("price") if live_quote else technical_data.get("latest_close"),
        "quote_time": quote.get("quote_time") if live_quote else None,
        "composite_score": factor_data.get("composite_score") if isinstance(factor_data, dict) else None,
        "factor_history_latest_date": factor_history_data.get("latest_factor_date") if isinstance(factor_history_data, dict) else None,
        "factor_history_confidence": (factor_history_data.get("summary") or {}).get("confidence") if isinstance(factor_history_data, dict) else None,
        "composite_market_percentile": _factor_history_percentile(factor_history_data, "composite_score"),
        "missing_factors": ((factor_data.get("summary") or {}).get("missing") if isinstance(factor_data, dict) else []) or [],
        "factor_effective_positive": [
            row.get("factor_name")
            for row in ((factor_history_data.get("summary") or {}).get("effective_positive_factors") or [])
        ] if isinstance(factor_history_data, dict) else [],
        "factor_effective_negative": [
            row.get("factor_name")
            for row in ((factor_history_data.get("summary") or {}).get("effective_negative_factors") or [])
        ] if isinstance(factor_history_data, dict) else [],
        "strong_research_factors": [row.get("factor") for row in (factor_research.get("strong_factors") or [])],
        "weak_research_factors": [row.get("factor") for row in (factor_research.get("weak_factors") or [])],
        "event_samples": event_research.get("samples"),
        "realtime_fund_flow_main_net": realtime_latest.get("main_net"),
        "realtime_fund_flow_provider": realtime_flow_data.get("provider") if isinstance(realtime_flow_data, dict) else None,
        "historical_fund_flow_provider": historical_flow_data.get("provider") if isinstance(historical_flow_data, dict) else None,
        "historical_fund_flow_positive_rate": historical_summary.get("positive_rate"),
    }


def _factor_history_percentile(data: Any, factor_name: str) -> Any:
    if not isinstance(data, dict):
        return None
    for row in data.get("factors") or []:
        if isinstance(row, dict) and row.get("factor_name") == factor_name:
            return row.get("market_percentile")
    return None
