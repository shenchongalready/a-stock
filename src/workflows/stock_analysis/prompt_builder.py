from __future__ import annotations

from src.workflows.stock_analysis.common import *  # noqa: F403
from src.workflows.stock_analysis.formatting import _factor_history_prompt_lines, _format_factor_items, _format_missing_factor_labels, _research_conclusion_prompt_lines
from src.workflows.stock_analysis.prompt_budget import (
    FULL_FETCHED_ITEM_CHAR_LIMIT,
    FULL_FETCHED_ITEM_LIMIT,
    STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET,
    STOCK_ANALYSIS_SYSTEM_PROMPT,
    append_announcement_fetch,
    append_output_requirements,
    finalize_stock_prompt,
)

def _build_stock_prompt(state: StockAnalysisState) -> str:
    basic = state.get("stock_basic") or {}
    indicators = state.get("indicators") or {}
    risks = state.get("fundamental_risks") or []
    peers = state.get("industry_peers") or []
    financials = (state.get("financials") or [])[:4]
    indicator_rows = state.get("financial_indicators") or []
    income_rows = state.get("income_statements") or []
    balance_rows = state.get("balance_sheets") or []
    cashflow_rows = state.get("cashflow_statements") or []
    context = state.get("investment_context") or {}
    price = context.get("price") or {}
    valuation = context.get("valuation") or {}
    valuation_data = valuation.get("data") if valuation.get("ok") else {}
    percentile = context.get("valuation_percentile") or {}
    percentile_data = percentile.get("data") if percentile.get("ok") else {}
    technical = context.get("technical") or {}
    technical_data = technical.get("data") if technical.get("ok") else {}
    concept = context.get("concept") or {}
    concept_data = concept.get("data") if concept.get("ok") else {}
    capital_layer = context.get("capital_layer") or {}
    capital_data = capital_layer.get("data") if capital_layer.get("ok") else {}
    corporate_actions = context.get("corporate_actions") or {}
    factor_snapshot = context.get("factor_snapshot") or {}
    factor_data = factor_snapshot.get("data") if factor_snapshot.get("ok") else {}
    factor_history = context.get("factor_history_summary") or {}
    factor_history_data = factor_history.get("data") if factor_history.get("ok") else {}
    market_regime = context.get("market_regime") or {}
    regime_data = market_regime.get("data") if market_regime.get("ok") else {}
    event_factor_stats = context.get("event_factor_stats") or {}
    event_factor_data = event_factor_stats.get("data") if event_factor_stats.get("ok") else {}
    research_conclusions = context.get("research_conclusions") or {}
    research_conclusion_data = research_conclusions.get("data") if research_conclusions.get("ok") else {}
    research_signals = context.get("research_signals") or {}
    research_data = research_signals.get("data") if research_signals.get("ok") else {}
    research_summary = (research_data or {}).get("summary") or {}
    related_news = context.get("related_news") or []
    recent_events = context.get("recent_events") or []
    announcement_fetch = context.get("announcement_fetch") or {}
    announcement_fetch_data = announcement_fetch.get("data") if announcement_fetch.get("ok") else {}
    announcement_insights = context.get("announcement_insights") or []
    lines = [
        f"# 个股分析输入 - {basic.get('ts_code') or state.get('ts_code')}",
        "",
        "## 基础信息",
        f"- 名称: {basic.get('name')}",
        f"- 行业: {basic.get('industry')}",
        f"- 上市日期: {basic.get('list_date')}",
        "",
        "## 技术指标",
        f"- 最新收盘: {indicators.get('latest_close')}",
        f"- 当前价: {indicators.get('current_price')}（来源={_price_source_label(indicators.get('price_source'))}, 报价时间={indicators.get('quote_time')}, 实时涨跌幅={indicators.get('realtime_pct_chg')}%）",
        f"- 技术价格口径: {indicators.get('price_adjust_mode')}；复权因子样本={indicators.get('adj_factor_samples')}；MA/动量/回撤优先使用前复权序列",
        f"- MA5: {indicators.get('ma5')}, MA20: {indicators.get('ma20')}, MA60: {indicators.get('ma60')}",
        f"- MA5 vs MA20: {indicators.get('ma5_vs_ma20')}, MA20 vs MA60: {indicators.get('ma20_vs_ma60')}",
        f"- PE_TTM: {indicators.get('pe_ttm')}, PB: {indicators.get('pb')}, 换手率: {indicators.get('turnover_rate')}",
        f"- 总市值: {indicators.get('total_mv')}",
        "",
        "## 近期价格位置与交易背景",
        f"- 最新交易日: {price.get('latest_trade_date')}, 最新收盘: {price.get('latest_close')}",
        f"- 当前价: {price.get('current_price')}（来源={_price_source_label(price.get('price_source'))}, 报价时间={price.get('quote_time')}, 实时涨跌幅={price.get('realtime_pct_chg')}%）",
        f"- 连续价格口径: {price.get('price_adjust_mode')}；latest_adjusted_close={price.get('latest_adjusted_close')}；adj_factor_samples={price.get('adj_factor_samples')}；missing_adj_factor_count={price.get('missing_adj_factor_count')}",
        f"- 5日涨跌: {price.get('pct_change_5d')}%, 20日涨跌: {price.get('pct_change_20d')}%, 60日涨跌: {price.get('pct_change_60d')}%",
        f"- 20日区间: {price.get('low_20d')} ~ {price.get('high_20d')}, 60日区间: {price.get('low_60d')} ~ {price.get('high_60d')}",
        f"- 距MA20: {price.get('distance_to_ma20_pct')}%, 距MA60: {price.get('distance_to_ma60_pct')}%",
        f"- 到20日低点空间: {price.get('downside_to_20d_low_pct')}%, 到20日高点空间: {price.get('upside_to_20d_high_pct')}%",
        f"- 距60日高点回撤: {price.get('drawdown_from_60d_high_pct')}%",
        "",
        "## 多因子输入层",
    ]
    if factor_data:
        factor_labels = {f.get("key"): f.get("label") or f.get("key") for f in (factor_data.get("factors") or [])}
        lines.extend(
            [
                f"- composite_score: {factor_data.get('composite_score')}, direction={factor_data.get('composite_direction')}",
                f"- top_positive: {_format_factor_items((factor_data.get('summary') or {}).get('top_positive'))}",
                f"- top_negative: {_format_factor_items((factor_data.get('summary') or {}).get('top_negative'))}",
                f"- missing_factors: {_format_missing_factor_labels((factor_data.get('summary') or {}).get('missing'), factor_labels)}",
            ]
        )
        for factor in (factor_data.get("factors") or []):
            lines.append(
                f"- {factor.get('key')} / {factor.get('label')}: score={factor.get('score')}, "
                f"direction={factor.get('direction')}, confidence={factor.get('confidence')}, "
                f"evidence={factor.get('evidence')}, note={factor.get('note') or factor.get('missing_reason')}"
            )
    else:
        lines.append(f"- N/A: {factor_snapshot.get('error') if isinstance(factor_snapshot, dict) else 'no data'}")

    lines.extend(_factor_history_prompt_lines(factor_history_data, error=factor_history.get("error") if isinstance(factor_history, dict) else None))

    lines.extend([
        "",
        "## 市场状态 / 风格 Regime",
    ])
    if regime_data:
        lines.append(
            f"- market_phase={regime_data.get('market_phase')}, label={regime_data.get('market_label')}, "
            f"style_tilts={regime_data.get('style_tilts')}"
        )
        lines.append(f"- dynamic_weights={regime_data.get('dynamic_weights')}")
        lines.append(f"- adjustment_reasons={regime_data.get('adjustment_reasons')}")
        signals = regime_data.get("signals") or {}
        lines.append(f"- market_return_20d={signals.get('market_return_20d')}")
        lines.append(f"- style_spreads={signals.get('style_spreads')}")
    else:
        lines.append(f"- N/A: {market_regime.get('error') if isinstance(market_regime, dict) else 'no data'}")

    lines.extend([
        "",
        "## 事件因子闭环",
    ])
    if event_factor_data:
        stock_stats = event_factor_data.get("stock") or {}
        global_stats = event_factor_data.get("global") or {}
        lines.append(f"- stock_event_samples={stock_stats.get('samples')}, highlights={stock_stats.get('highlights')}")
        lines.append(f"- stock_source_stats={stock_stats.get('source_stats')}")
        lines.append(f"- global_top_event_types={global_stats.get('top_event_types')}")
        lines.append(f"- global_source_stats={global_stats.get('source_stats')}")
        lines.extend(_research_conclusion_prompt_lines(research_conclusion_data))
    else:
        lines.append(f"- N/A: {event_factor_stats.get('error') if isinstance(event_factor_stats, dict) else 'no data'}")
        lines.extend(_research_conclusion_prompt_lines(research_conclusion_data, error=research_conclusions.get("error") if isinstance(research_conclusions, dict) else None))

    lines.extend([
        "",
        "## 估值结论与历史分位",
        f"- verdict: {valuation_data.get('verdict')}",
        f"- PE_TTM: {valuation_data.get('pe_ttm')}, 净利同比: {valuation_data.get('growth_pct')}%, PEG: {valuation_data.get('peg')}",
        f"- 30x锚点偏离: {valuation_data.get('anchor_deviation_pct')}%, reason: {valuation_data.get('reason')}",
        f"- 历史分位: {percentile_data.get('percentiles')}",
        "",
        "## 技术信号",
        f"- snapshot: {technical_data.get('snapshot')}",
        f"- signals: {technical_data.get('signals')}",
        "",
        "## 概念与近期消息",
        f"- 概念数量: {len(concept_data.get('concepts') or [])}",
        f"- 主要概念: {[c.get('name') for c in (concept_data.get('concepts') or [])[:10]]}",
        f"- 龙头标签: {(concept_data.get('leadership') or {}).get('popularity_tag')}, is_leader={(concept_data.get('leadership') or {}).get('is_leader')}",
    ])
    if related_news:
        lines.append("- 相关新闻:")
        for n in related_news[:8]:
            lines.append(
                f"  - [{n.get('published_at')}] [{n.get('impact_level')}/{n.get('sentiment')}] "
                f"{n.get('title')}（{n.get('source')}）"
            )
    else:
        lines.append("- 相关新闻: 暂无")

    lines.append("")
    lines.append("## 资金层与筹码压力")
    capital_signal = (capital_data or {}).get("structured_signal") or {}
    if capital_data:
        margin = ((capital_data.get("margin_trading") or {}).get("latest") or {})
        holder = ((capital_data.get("holder_num") or {}).get("latest") or {})
        lines.append(f"- structured_signal: {capital_signal}")
        lines.append(
            f"- margin_latest: date={margin.get('trade_date')}, balance={margin.get('rzrqye')}, "
            f"change_pct={(capital_data.get('margin_trading') or {}).get('latest_balance_change_pct')}"
        )
        lines.append(f"- holder_latest: {holder}")
        lines.append(f"- block_trades_summary: {(capital_data.get('block_trades') or {}).get('summary') or {}}")
        lines.append(f"- unlock_summary: {(capital_data.get('unlock_warnings') or {}).get('summary') or {}}")
        lines.append(f"- dividend_summary: {(capital_data.get('dividend_history') or {}).get('summary') or {}}")
    else:
        lines.append(f"- N/A: {capital_layer.get('error') if isinstance(capital_layer, dict) else 'no data'}")

    lines.append("")
    lines.append("## 分红送转 / 除权除息因子")
    if corporate_actions:
        lines.append(f"- summary: {corporate_actions.get('summary')}")
        lines.append(f"- price_adjustment_note: {corporate_actions.get('price_adjustment_note')}")
        recent_actions = corporate_actions.get("recent_or_upcoming") or []
        latest_actions = corporate_actions.get("latest_actions") or []
        if recent_actions:
            lines.append(f"- recent_or_upcoming_actions: {recent_actions}")
        elif latest_actions:
            lines.append(f"- latest_actions: {latest_actions}")
        else:
            lines.append("- actions: N/A")
    else:
        lines.append("- N/A")

    lines.append("")
    lines.append("## 研报结构化信号")
    if research_summary:
        lines.append(
            f"- consensus={research_summary.get('consensus')}, confidence={research_summary.get('confidence')}, "
            f"count={research_summary.get('count')}, latest={research_summary.get('latest_publish_date')}"
        )
        lines.append(f"- sentiment_counts={research_summary.get('sentiment_counts')}")
        lines.append(f"- rating_distribution={research_summary.get('rating_distribution')}")
        lines.append(f"- key_points={research_summary.get('key_points')}")
    else:
        lines.append(f"- N/A: {research_signals.get('error') if isinstance(research_signals, dict) else 'no data'}")

    append_announcement_fetch(lines, announcement_fetch, announcement_fetch_data)

    lines.append("")
    lines.append("## 公告结构化解析")
    if announcement_insights:
        for item in announcement_insights[:8]:
            key_points = _parse_json_field(item.get("key_points"), [])
            metrics = _parse_json_field(item.get("metrics"), {})
            lines.append(f"- [{item.get('risk_level')}] {item.get('announcement_type')}: {item.get('title')}")
            if key_points:
                lines.append(f"  - key_points: {key_points}")
            if metrics:
                lines.append(f"  - metrics: {metrics}")
    else:
        lines.append("- 暂无已解析公告")

    lines.append("")
    lines.append("## 过去 7 天事件驱动摘要")
    if recent_events:
        for event in recent_events[:8]:
            source_tier = _source_tier_from_priority(event.get("source_priority"))
            sources = event.get("sources") or "unknown"
            validation = _parse_json_field(event.get("market_validation"), {})
            validation_status = validation.get("status") if isinstance(validation, dict) else None
            validation_verdict = validation.get("verdict") if isinstance(validation, dict) else None
            lines.append(
                f"- [{event.get('event_time')}] {event.get('event_title')} "
                f"({event.get('event_type')}/{event.get('polarity')}; source={source_tier}/{sources}) -> "
                f"{event.get('impact_direction')}/{event.get('impact_level')}, "
                f"confidence={event.get('final_confidence')}, "
                f"market_validation={validation_status or 'N/A'}"
                f"{'/' + validation_verdict if validation_verdict else ''}"
            )
            if event.get("reasoning"):
                lines.append(f"  - rationale: {event.get('reasoning')}")
            if event.get("risks"):
                lines.append(f"  - risk: {event.get('risks')}")
    else:
        lines.append("- 暂无已映射到该股票的事件。")

    lines.extend([
        "",
        "## 最近财务指标 (近 4 期)",
    ])
    lines.extend(
        [
            f"- financial_indicators: {len(indicator_rows)} rows",
            f"- income_statements: {len(income_rows)} rows",
            f"- balance_sheets: {len(balance_rows)} rows",
            f"- cashflow_statements: {len(cashflow_rows)} rows",
            f"- selected_source: {'financial_indicators' if indicator_rows else 'derived_from_statements'}",
        ]
    )
    if financials:
        for f in financials:
            lines.append(
                f"- {f.get('end_date')} ROE={f.get('roe')} 毛利率={f.get('grossprofit_margin')} "
                f"净利率={f.get('netprofit_margin')} 负债率={f.get('debt_to_assets')} EPS={f.get('eps')}"
            )
            lines.append(
                f"  derived: revenue={f.get('total_revenue')} net_profit={f.get('n_income_attr_p')} "
                f"op_cashflow={f.get('n_cashflow_act')} free_cashflow={f.get('free_cashflow')}"
            )
    else:
        lines.append("- 暂无")

    lines.append("")
    lines.append("## 行业对比 (同行业市值前 10)")
    if peers:
        for p in peers[:10]:
            lines.append(f"- {p.get('ts_code')} {p.get('name')} PE={p.get('pe_ttm')} PB={p.get('pb')} 市值={p.get('total_mv')}")
    else:
        lines.append("- 暂无")

    lines.append("")
    lines.append("## 基本面风险（规则识别）")
    if risks:
        lines.extend([f"- {r}" for r in risks])
    else:
        lines.append("- 暂无显著基本面风险")

    append_output_requirements(lines)
    return finalize_stock_prompt(lines, state, token_budget=STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET)

__all__ = ['STOCK_ANALYSIS_SYSTEM_PROMPT', '_build_stock_prompt']
