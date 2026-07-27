from __future__ import annotations

from src.workflows.stock_analysis.common import *  # noqa: F403
from src.workflows.stock_analysis.formatting import _format_factor_items, _format_missing_factor_labels

def _build_decision_panel(state: StockAnalysisState) -> list[str]:
    context = state.get("investment_context") or {}
    factor_snapshot = context.get("factor_snapshot") or {}
    factor_data = factor_snapshot.get("data") if factor_snapshot.get("ok") else {}
    market_regime = context.get("market_regime") or {}
    regime_data = market_regime.get("data") if market_regime.get("ok") else {}
    price = context.get("price") or {}
    corporate_actions = context.get("corporate_actions") or {}
    risks = state.get("fundamental_risks") or []

    composite = _to_float((factor_data or {}).get("composite_score"))
    missing = ((factor_data or {}).get("summary") or {}).get("missing") or []
    top_positive = ((factor_data or {}).get("summary") or {}).get("top_positive") or []
    top_negative = ((factor_data or {}).get("summary") or {}).get("top_negative") or []
    factor_labels = {f.get("key"): f.get("label") or f.get("key") for f in ((factor_data or {}).get("factors") or [])}
    adjustment_risk = bool(corporate_actions.get("has_price_adjustment_risk"))
    price_adjusted = bool(corporate_actions.get("price_adjusted"))

    if composite is None:
        stance = "等待确认"
        confidence = "低"
    elif (
        composite >= thresholds.STOCK_ANALYSIS_STANCE_ACTIVE_CUTOFF
        and len(missing) <= thresholds.STOCK_ANALYSIS_ACTIVE_MISSING_FACTOR_MAX
        and not risks
    ):
        stance = "积极跟踪"
        confidence = "中高"
    elif composite >= thresholds.STOCK_ANALYSIS_STANCE_WAIT_CUTOFF:
        stance = "等待确认"
        confidence = "中"
    elif composite >= thresholds.STOCK_ANALYSIS_STANCE_DEFENSIVE_CUTOFF:
        stance = "防守观望"
        confidence = "中"
    else:
        stance = "规避"
        confidence = "中"
    if len(missing) >= thresholds.STOCK_ANALYSIS_LOW_CONFIDENCE_MISSING_FACTOR_MIN or (adjustment_risk and not price_adjusted):
        confidence = "低" if confidence == "中" else confidence

    triggers = [
        f"当前价 {price.get('current_price')}，报价时间 {price.get('quote_time')}",
        f"距 MA20 {price.get('distance_to_ma20_pct')}%，距 MA60 {price.get('distance_to_ma60_pct')}%",
        f"20 日区间 {price.get('low_20d')} ~ {price.get('high_20d')}",
    ]
    invalidations = [
        "综合因子分跌破 50 或关键正向因子转弱",
        "事件/公告因子转为高置信负面",
    ]
    if adjustment_risk and not price_adjusted:
        invalidations.append("除权除息导致未复权价格序列失真，需先用复权价重算技术指标")
    elif adjustment_risk:
        invalidations.append("除权日前后实时价、成交量与前复权技术序列出现异常背离")
    if missing:
        invalidations.append(f"缺失因子未补齐：{_format_missing_factor_labels(missing, factor_labels)}")

    return [
        "## 决策面板",
        f"- 当前立场: {stance}",
        f"- 置信度: {confidence}",
        f"- 综合因子分: {composite if composite is not None else 'N/A'}",
        f"- 市场状态: {regime_data.get('market_label') or 'N/A'}；风格={regime_data.get('style_tilts') or 'N/A'}",
        f"- 最强因子: {_format_factor_items(top_positive)}",
        f"- 最弱因子: {_format_factor_items(top_negative)}",
        f"- 缺失因子: {_format_missing_factor_labels(missing, factor_labels)}",
        f"- 触发条件: {'；'.join(triggers)}",
        f"- 失效条件: {'；'.join(invalidations)}",
        f"- 分红/除权提醒: {corporate_actions.get('price_adjustment_note') or 'N/A'}",
        "",
    ]

def _compose_stock_markdown(state: StockAnalysisState) -> str:
    basic = state.get("stock_basic") or {}
    indicators = state.get("indicators") or {}
    risks = state.get("fundamental_risks") or []
    llm_meta = state.get("llm_meta") or {}
    if state.get("llm_content"):
        llm_status = "已调用 LLM"
    elif state.get("skip_llm") or llm_meta.get("skipped"):
        llm_status = "本次手动跳过 LLM"
    elif llm_meta.get("error"):
        llm_status = f"LLM 调用失败：{llm_meta.get('error')}"
    else:
        llm_status = "LLM 未返回内容"
    section_validation = llm_meta.get("section_validation") or {}
    missing_sections = section_validation.get("missing") or []
    missing_contexts = state.get("missing") or []
    data_quality = state.get("data_quality") or {}
    data_quality_status = data_quality.get("status") or "unknown"
    data_quality_reasons = data_quality.get("reasons") or []
    md = [
        f"# 个股分析 - {state.get('ts_code')} {basic.get('name') or ''}",
        "",
        f"- 行业: {basic.get('industry')}",
        f"- 最新收盘: {indicators.get('latest_close')}",
        f"- 当前价: {indicators.get('current_price')}（来源={_price_source_label(indicators.get('price_source'))}, 报价时间={indicators.get('quote_time')}）",
        f"- 估值: PE_TTM={indicators.get('pe_ttm')}, PB={indicators.get('pb')}",
        "",
        *_build_decision_panel(state),
        "## LLM 调用状态",
        f"- {llm_status}",
        f"- 模型: {llm_meta.get('model') or 'N/A'}",
        f"- LLM 配置: {llm_meta.get('profile_name') or 'N/A'}（ID={llm_meta.get('profile_id') or 'N/A'}）",
        f"- 审计ID: {llm_meta.get('audit_id') or 'N/A'}",
        f"- 外部调用审计ID: {llm_meta.get('external_audit_id') or 'N/A'}",
        f"- 九段模板验收: {'通过' if section_validation.get('ok') else '未通过'}"
        f"{'；自动补齐=' + '、'.join(missing_sections) if missing_sections else ''}",
        "",
        "## 数据质量门禁",
        f"- 状态: {data_quality_status}",
        f"- 等级: {data_quality.get('grade') or 'N/A'}",
        f"- as_of: {data_quality.get('as_of') or 'N/A'}",
        *([f"- 原因: {reason}" for reason in data_quality_reasons] if data_quality_reasons else ["- 原因: 暂无"]),
        "",
        "## 降级数据缺口",
        *(
            [f"- {item.get('node')}: {item.get('reason')}" for item in missing_contexts]
            if missing_contexts
            else ["- 暂无"]
        ),
        "",
        "## LLM 分析",
        state.get("llm_content") or "（未生成 LLM 正文，以下仅展示规则结果与数据快照）",
        "",
        "## 基本面风险",
    ]
    md.extend([f"- {r}" for r in risks] if risks else ["- 暂无"])
    md.append("")
    md.append("## 数据快照")
    md.append("```")
    md.append(state.get("llm_user_prompt", ""))
    md.append("```")
    return "\n".join(md)

def _stock_report_citations(state: StockAnalysisState) -> list[dict[str, Any]]:
    ts_code = state.get("ts_code")
    context = state.get("investment_context") or {}
    price = context.get("price") or {}
    llm_meta = state.get("llm_meta") or {}
    citations: list[dict[str, Any]] = [
        {
            "source_type": "market_data",
            "title": f"{ts_code} daily quote and valuation inputs",
            "url": None,
            "object_asset_id": None,
            "time": price.get("latest_trade_date") or price.get("quote_time"),
            "confidence": None,
        }
    ]
    if llm_meta.get("audit_id"):
        citations.append(
            {
                "source_type": "llm_call",
                "title": "stock_analysis LLM audit",
                "url": None,
                "object_asset_id": None,
                "time": None,
                "confidence": None,
            }
        )
    for news in (context.get("related_news") or [])[:5]:
        citations.append(
            {
                "source_type": "news",
                "title": news.get("title"),
                "url": None,
                "object_asset_id": None,
                "time": news.get("published_at"),
                "confidence": None,
            }
        )
    for event in (context.get("recent_events") or [])[:5]:
        citations.append(
            {
                "source_type": "event",
                "title": event.get("event_title"),
                "url": None,
                "object_asset_id": None,
                "time": event.get("event_time"),
                "confidence": _to_float(event.get("final_confidence")),
            }
        )
    return citations

def _stock_report_structured_fields(state: StockAnalysisState) -> dict[str, Any]:
    llm_meta = state.get("llm_meta") or {}
    section_validation = llm_meta.get("section_validation") or {}
    data_quality = state.get("data_quality") or {}
    missing_sections = list(section_validation.get("auto_filled") or section_validation.get("missing") or [])
    missing_sections.extend([str(item.get("node")) for item in (state.get("missing") or []) if item.get("node")])
    if data_quality.get("status") in {"stale", "missing"}:
        missing_sections.append("data_quality")
    sections = build_stock_report_sections_from_llm(
        state.get("llm_content"),
        section_validation=section_validation,
        skipped=bool(state.get("skip_llm") or llm_meta.get("skipped")),
        error=llm_meta.get("error"),
    )
    sections.append(
        {
            "key": "data_quality",
            "title": "数据质量门禁",
            "content": data_quality,
            "status": "ok" if data_quality.get("status") == "fresh" else "degraded",
            "missing_reason": "; ".join(data_quality.get("reasons") or []) if data_quality.get("status") in {"stale", "missing"} else None,
        }
    )
    return {
        "subject_ts_code": state.get("ts_code"),
        "sections": sections,
        "citations": _stock_report_citations(state),
        "confidence": None,
        "model": llm_meta.get("model"),
        "audit_id": str(llm_meta.get("audit_id")) if llm_meta.get("audit_id") is not None else None,
        "external_audit_id": (
            str(llm_meta.get("external_audit_id")) if llm_meta.get("external_audit_id") is not None else None
        ),
        "missing_sections": missing_sections,
    }

__all__ = ['_build_decision_panel', '_compose_stock_markdown', '_stock_report_citations', '_stock_report_structured_fields']
