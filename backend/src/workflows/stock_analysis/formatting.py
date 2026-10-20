from __future__ import annotations

from src.workflows.stock_analysis.common import *  # noqa: F403

def _llm_degradation_reason(section_validation: dict[str, Any]) -> str:
    if section_validation.get("refusal"):
        return "LLM 返回拒答/无法分析内容，报告降级。"
    missing = section_validation.get("missing") or []
    invalid = section_validation.get("invalid") or []
    if missing or invalid:
        return "LLM 九段内容不达标：" + "、".join([str(item) for item in (missing or invalid)[:5]])
    return "LLM 未返回可验证正文，报告降级。"

def _format_factor_items(items: Any) -> str:
    if not items:
        return "N/A"
    parts = []
    for item in items[:3] if isinstance(items, list) else []:
        if not isinstance(item, dict):
            parts.append(str(item))
            continue
        label = item.get("label") or item.get("key") or "N/A"
        score = item.get("score")
        parts.append(f"{label}({score})" if score is not None else str(label))
    return "、".join(parts) if parts else "N/A"

def _format_missing_factor_labels(items: Any, labels: dict[str, Any] | None = None) -> str:
    if not items:
        return "无"
    labels = labels or {}
    values = []
    for item in items[:5] if isinstance(items, list) else []:
        values.append(str(labels.get(item) or item))
    return "、".join(values) if values else "无"

def _factor_history_prompt_lines(data: Any, error: str | None = None) -> list[str]:
    lines = ["", "## 历史因子验证摘要"]
    if not isinstance(data, dict) or not data:
        lines.append(f"- N/A: {error or 'no data'}；因子验证置信度下降。")
        return lines
    summary = data.get("summary") or {}
    lines.append(
        f"- source={data.get('source')}, latest_factor_date={data.get('latest_factor_date')}, "
        f"query_version={data.get('query_version')}, confidence={summary.get('confidence')}"
    )
    lines.append(f"- top_current_factors={_format_factor_history_rows(summary.get('top_current_factors'))}")
    lines.append(f"- effective_positive={_format_factor_history_effect_rows(summary.get('effective_positive_factors'))}")
    lines.append(f"- effective_negative={_format_factor_history_effect_rows(summary.get('effective_negative_factors'))}")
    missing = summary.get("missing_factors") or []
    if missing:
        lines.append(f"- missing_history_factors={missing}；因子验证置信度下降。")
    for factor in (data.get("factors") or [])[:6]:
        if not isinstance(factor, dict):
            continue
        effect_365 = (factor.get("effectiveness") or {}).get("365d") or {}
        effect_1095 = (factor.get("effectiveness") or {}).get("1095d") or {}
        cache_note = ""
        if effect_365.get("error") or effect_1095.get("error"):
            cache_note = "；样本或缓存不足，因子验证置信度下降"
        lines.append(
            f"- {factor.get('factor_name')}: current={factor.get('current_value')}, "
            f"market_pct={factor.get('market_percentile')}, "
            f"own_1y={((factor.get('own_history') or {}).get('365d') or {}).get('percentile')}, "
            f"1y={effect_365.get('conclusion')}/RankIC={effect_365.get('avg_rank_ic')}/spread={effect_365.get('avg_spread')}/days={effect_365.get('day_count')}, "
            f"3y={effect_1095.get('conclusion')}/RankIC={effect_1095.get('avg_rank_ic')}/spread={effect_1095.get('avg_spread')}/days={effect_1095.get('day_count')}"
            f"{cache_note}"
        )
    return lines

def _format_factor_history_rows(items: Any) -> str:
    if not isinstance(items, list) or not items:
        return "N/A"
    parts = []
    for item in items[:5]:
        if isinstance(item, dict):
            parts.append(
                f"{item.get('factor_name')}(value={item.get('current_value')}, market_pct={item.get('market_percentile')})"
            )
    return "；".join(parts) if parts else "N/A"

def _format_factor_history_effect_rows(items: Any) -> str:
    if not isinstance(items, list) or not items:
        return "N/A"
    parts = []
    for item in items[:5]:
        if isinstance(item, dict):
            parts.append(
                f"{item.get('factor_name')}(spread={item.get('avg_spread')}, positive={item.get('positive_spread_ratio')}, {item.get('conclusion')})"
            )
    return "；".join(parts) if parts else "N/A"

def _research_conclusion_prompt_lines(data: Any, error: str | None = None) -> list[str]:
    lines = ["", "## 因子/事件研究结论（用于动态降权或加权）"]
    if not isinstance(data, dict) or not data:
        lines.append(f"- N/A: {error or 'no data'}")
        return lines
    factor_research = data.get("factor_research") or {}
    event_research = data.get("event_research") or {}
    global_event_research = data.get("global_event_research") or {}
    lines.append(f"- factor_research_strong={_format_research_rows(factor_research.get('strong_factors'), key='factor')}")
    lines.append(f"- factor_research_weak={_format_research_rows(factor_research.get('weak_factors'), key='factor')}")
    lines.append(f"- factor_research_all={_format_research_rows(factor_research.get('items'), key='factor')}")
    lines.append(f"- stock_event_source_conclusions={_format_event_research_rows(event_research.get('source_conclusions'))}")
    lines.append(f"- stock_event_type_conclusions={_format_event_research_rows(event_research.get('event_type_conclusions'))}")
    lines.append(f"- global_event_source_conclusions={_format_event_research_rows(global_event_research.get('source_conclusions'))}")
    return lines

def _format_research_rows(items: Any, *, key: str) -> str:
    if not isinstance(items, list) or not items:
        return "N/A"
    parts: list[str] = []
    for item in items[:8]:
        if not isinstance(item, dict):
            continue
        parts.append(
            f"{item.get(key)}({item.get('effectiveness')}, RankIC={item.get('mean_rank_ic')}, "
            f"spread={item.get('mean_spread')}, dates={item.get('dates')})"
        )
    return "；".join(parts) if parts else "N/A"

def _format_event_research_rows(items: Any) -> str:
    if not isinstance(items, list) or not items:
        return "N/A"
    parts: list[str] = []
    for item in items[:8]:
        if not isinstance(item, dict):
            continue
        label = item.get("label") or item.get("key")
        parts.append(
            f"{label}({item.get('effectiveness')}, validated={item.get('validated')}, "
            f"win_rate={item.get('win_rate')}, T5={item.get('avg_t5_return_pct')})"
        )
    return "；".join(parts) if parts else "N/A"

__all__ = ['_llm_degradation_reason', '_format_factor_items', '_format_missing_factor_labels', '_factor_history_prompt_lines', '_format_factor_history_rows', '_format_factor_history_effect_rows', '_research_conclusion_prompt_lines', '_format_research_rows', '_format_event_research_rows']
