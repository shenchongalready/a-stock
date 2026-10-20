from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from src.services.market.price_adjustment_service import complete_qfq_rows
from src.workflows.stock_analysis.common import *  # noqa: F403


_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def _shanghai_today(now_utc: datetime | None = None) -> date:
    current = now_utc or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(_SHANGHAI_TZ).date()


def _recent_event_window(
    latest_trade_date: object,
    *,
    now_utc: datetime | None = None,
) -> tuple[datetime, datetime]:
    as_of = _parse_date(latest_trade_date) or _shanghai_today(now_utc)
    start_date = as_of - timedelta(days=6)
    end_date = as_of + timedelta(days=1)
    return (
        datetime.combine(start_date, time.min, tzinfo=_SHANGHAI_TZ),
        datetime.combine(end_date, time.min, tzinfo=_SHANGHAI_TZ),
    )


def load_investment_context_node(state: StockAnalysisState) -> StockAnalysisState:
    ts_code = state["ts_code"]
    quotes = state.get("quotes") or []
    adjusted = state.get("adjusted_quotes") or {}
    adjusted_data = adjusted.get("data") if adjusted.get("ok") else {}
    adjusted_rows, qfq_meta = complete_qfq_rows(adjusted_data or {})
    chrono_quotes = adjusted_rows
    closes = [_to_float(q.get("close_adj")) for q in chrono_quotes]
    highs = [_to_float(q.get("high_adj")) for q in chrono_quotes]
    lows = [_to_float(q.get("low_adj")) for q in chrono_quotes]
    latest = chrono_quotes[-1] if chrono_quotes else {}
    latest_raw_row = quotes[0] if quotes else {}
    latest_close = closes[-1] if closes else None
    latest_raw_close = _to_float(latest.get("raw_close")) if adjusted_rows else _to_float(latest_raw_row.get("close"))
    realtime = state.get("realtime_quote") or {}
    quote = realtime.get("data") if realtime.get("ok") else None
    realtime_price = _quote_price(quote)
    current_price = realtime_price or latest_raw_close or latest_close

    def change(days: int) -> float | None:
        if len(closes) <= days or closes[-days - 1] is None:
            return None
        return _pct_change(current_price, closes[-days - 1])

    recent_highs_20 = [v for v in highs[-20:] if v is not None]
    recent_lows_20 = [v for v in lows[-20:] if v is not None]
    recent_highs_60 = [v for v in highs[-60:] if v is not None]
    recent_lows_60 = [v for v in lows[-60:] if v is not None]
    high_20 = max(recent_highs_20) if recent_highs_20 else None
    low_20 = min(recent_lows_20) if recent_lows_20 else None
    high_60 = max(recent_highs_60) if recent_highs_60 else None
    low_60 = min(recent_lows_60) if recent_lows_60 else None

    indicators = state.get("indicators") or {}
    price_context = {
        "latest_trade_date": str(latest.get("trade_date") or latest_raw_row.get("trade_date") or "")[:10] or None,
        "latest_close": _round_or_none(latest_raw_close or latest_close),
        "latest_adjusted_close": _round_or_none(latest_close),
        "current_price": _round_or_none(current_price),
        "price_source": "realtime" if realtime_price is not None else "daily_close",
        "quote_time": (quote or {}).get("quote_time") if realtime_price is not None else None,
        "realtime_pct_chg": _round_or_none((quote or {}).get("pct_chg")) if realtime_price is not None else None,
        "price_adjust_mode": "qfq",
        "price_adjusted": not qfq_meta["degraded"],
        "adj_factor_samples": (adjusted_data or {}).get("adj_factor_samples"),
        "missing_adj_factor_count": qfq_meta["missing_adj_factor_count"],
        "degraded": qfq_meta["degraded"],
        "degrade_reasons": qfq_meta["degrade_reasons"],
        "price_adjustment_meta": qfq_meta,
        "pct_change_5d": _round_or_none(change(5)),
        "pct_change_20d": _round_or_none(change(20)),
        "pct_change_60d": _round_or_none(change(60)),
        "high_20d": _round_or_none(high_20),
        "low_20d": _round_or_none(low_20),
        "high_60d": _round_or_none(high_60),
        "low_60d": _round_or_none(low_60),
        "distance_to_ma20_pct": _round_or_none(_pct_change(current_price, indicators.get("ma20"))),
        "distance_to_ma60_pct": _round_or_none(_pct_change(current_price, indicators.get("ma60"))),
        "downside_to_20d_low_pct": _round_or_none(_pct_change(low_20, current_price)),
        "upside_to_20d_high_pct": _round_or_none(_pct_change(high_20, current_price)),
        "drawdown_from_60d_high_pct": _round_or_none(_pct_change(current_price, high_60)),
    }

    from src.services.stock.analytics_service import analyze_valuation_percentile
    from src.services.providers.baidu_concept_service import fetch_concept_attribution
    from src.services.providers.eastmoney_capital_layer_service import fetch_capital_layer_snapshot
    from src.services.providers.eastmoney_research_service import fetch_research_signals
    from src.services.factor.factor_history_summary_service import get_factor_history_summary
    from src.services.factor.factor_service import compute_factor_snapshot
    from src.services.event.event_factor_service import event_factor_context_for_stock
    from src.services.market.market_regime_service import compute_market_regime
    from src.services.stock.research_conclusion_service import stock_research_conclusions
    from src.services.stock.technical_service import detect_signals
    from src.services.account.valuation_service import analyze_valuation

    valuation = _safe_context("valuation_verdict", analyze_valuation, ts_code)
    percentile = _safe_context("valuation_percentile", analyze_valuation_percentile, ts_code=ts_code, window_days=1095)
    technical = _safe_context("technical_signals", detect_signals, ts_code, 250)
    concept = _safe_context("concept_attribution", fetch_concept_attribution, ts_code)
    capital_layer = _safe_context("capital_layer", fetch_capital_layer_snapshot, ts_code)
    research_signals = _safe_context("research_signals", fetch_research_signals, ts_code=ts_code, days=365, page_size=50)
    factor_snapshot = _safe_context("factor_snapshot", compute_factor_snapshot, ts_code=ts_code, include_external=False)
    factor_history_summary = _safe_context(
        "factor_history_summary",
        get_factor_history_summary,
        ts_code=ts_code,
        factors=["composite_score", "valuation", "liquidity", "momentum", "data_quality"],
        windows=(365, 1095),
        horizon_days=20,
        min_samples_per_date=50,
        compute_effectiveness_on_miss=False,
    )
    market_regime = _safe_context("market_regime", compute_market_regime)
    event_factor_stats = _safe_context("event_factor_stats", event_factor_context_for_stock, ts_code, days=365)
    research_conclusions = _safe_context("research_conclusions", stock_research_conclusions, ts_code, days=365)
    capital_data = capital_layer.get("data") if capital_layer.get("ok") else {}
    corporate_actions = _build_corporate_action_context(
        capital_data if isinstance(capital_data, dict) else {},
        {
            **(adjusted_data if isinstance(adjusted_data, dict) else {}),
            "adjusted": not qfq_meta["degraded"],
            "missing_factor_count": qfq_meta["missing_adj_factor_count"],
        },
    )
    if qfq_meta["degraded"]:
        reason = (qfq_meta["degrade_reasons"] or [{}])[0].get("reason") or "前复权行情不可用"
        state.setdefault("_degraded_nodes", {})["LoadInvestmentContextNode"] = reason

    related_news = [
        {
            "title": row.get("title"),
            "source": row.get("source"),
            "published_at": row.get("published_at"),
            "sentiment": row.get("sentiment"),
            "impact_level": row.get("impact_level"),
        }
        for row in list_news(limit=10, ts_code=ts_code)
    ]
    event_window_start, event_window_end = _recent_event_window(price_context.get("latest_trade_date"))
    event_rows = list_event_impacts(
        ts_code=ts_code,
        limit=8,
        window_start=event_window_start,
        window_end=event_window_end,
    )
    recent_events = [
        {
            "event_title": row.get("event_title"),
            "event_type": row.get("event_type"),
            "polarity": row.get("polarity"),
            "event_time": row.get("event_time"),
            "impact_direction": row.get("impact_direction"),
            "impact_level": row.get("impact_level"),
            "final_confidence": row.get("final_confidence"),
            "impact_path": row.get("impact_path"),
            "reasoning": row.get("reasoning"),
            "risks": row.get("risks"),
            "market_validation": row.get("market_validation"),
            "sources": row.get("sources"),
            "source_priority": row.get("source_priority"),
        }
        for row in event_rows
    ]
    announcement_fetch = _safe_context(
        "announcement_report_fetch",
        ensure_report_announcement_insights,
        ts_code,
        days=365,
        scan_limit=40,
        max_full_fetch=3,
        max_light_fill=12,
        min_full_score=70,
    )
    announcement_insights = [
        {
            "announcement_type": row.get("announcement_type"),
            "title": row.get("title"),
            "key_points": row.get("key_points"),
            "metrics": row.get("metrics"),
            "risk_level": row.get("risk_level"),
            "parsed_at": row.get("parsed_at"),
        }
        for row in list_announcement_insights(ts_code, limit=8)
    ]

    state["investment_context"] = {
        "price": price_context,
        "valuation": valuation,
        "valuation_percentile": percentile,
        "technical": technical,
        "concept": concept,
        "capital_layer": capital_layer,
        "corporate_actions": corporate_actions,
        "factor_snapshot": factor_snapshot,
        "factor_history_summary": factor_history_summary,
        "market_regime": market_regime,
        "event_factor_stats": event_factor_stats,
        "research_conclusions": research_conclusions,
        "research_signals": research_signals,
        "related_news": related_news,
        "recent_events": recent_events,
        "announcement_fetch": announcement_fetch,
        "announcement_insights": announcement_insights,
    }
    return state

__all__ = ['load_investment_context_node']
