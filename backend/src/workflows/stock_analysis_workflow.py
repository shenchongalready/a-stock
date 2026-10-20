from __future__ import annotations

from typing import Any

from src.workflows.stock_analysis import llm as _llm
from src.workflows.stock_analysis import runner as _runner
from src.workflows.stock_analysis.common import *  # noqa: F403
from src.workflows.stock_analysis.llm_sections import *  # noqa: F403
from src.workflows.stock_analysis.nodes import *  # noqa: F403
from src.workflows.stock_analysis.investment import *  # noqa: F403
from src.workflows.stock_analysis.formatting import *  # noqa: F403
from src.workflows.stock_analysis.prompt_builder import *  # noqa: F403
from src.workflows.stock_analysis.decision import *  # noqa: F403
from src.workflows.stock_analysis.llm import *  # noqa: F403
from src.workflows.stock_analysis.save import *  # noqa: F403
from src.workflows.stock_analysis.runner import *  # noqa: F403

# shim 块车(2026-07-10):原源码审计注释靶(51 行族)已删——审计测试改读
# facade + workflows/stock_analysis/*.py 拼接真源。


def _sync_facade_overrides() -> None:
    _runner.find_existing_report_by_business_key = find_existing_report_by_business_key
    _runner.STOCK_NODES = STOCK_NODES
    _llm.llm_chat = llm_chat


def llm_summarize_node(state: dict[str, Any]) -> dict[str, Any]:
    _sync_facade_overrides()
    return _llm.llm_summarize_node(state)


def run_stock_analysis_workflow(
    *,
    ts_code: str,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    llm_profile_id: int | None = None,
    model: str | None = None,
    skip_llm: bool = False,
) -> dict[str, Any]:
    _sync_facade_overrides()
    return _runner.run_stock_analysis_workflow(
        ts_code=ts_code,
        family_id=family_id,
        user_id=user_id,
        account_id=account_id,
        llm_profile_id=llm_profile_id,
        model=model,
        skip_llm=skip_llm,
    )


__all__ = ['_source_priority_case', '_source_tier_from_priority', '_infer_ts_code', '_resolve_ts_code', '_by_end_date', '_pct', '_pct_change', '_round_or_none', '_quote_price', '_price_source_label', '_safe_context', '_parse_date', '_build_corporate_action_context', '_derive_financials_from_statements', '_validate_stock_llm_sections', '_extract_stock_llm_section_bodies', '_section_content_is_substantive', '_looks_like_llm_refusal', '_ensure_stock_llm_sections', 'load_stock_node', 'load_financial_data_node', 'calculate_indicators_node', 'compare_industry_node', 'detect_fundamental_risks_node', 'load_investment_context_node', '_llm_degradation_reason', '_format_factor_items', '_format_missing_factor_labels', '_factor_history_prompt_lines', '_format_factor_history_rows', '_format_factor_history_effect_rows', '_research_conclusion_prompt_lines', '_format_research_rows', '_format_event_research_rows', '_build_stock_prompt', '_build_decision_panel', '_compose_stock_markdown', '_stock_report_citations', '_stock_report_structured_fields', 'llm_summarize_node', 'save_analysis_node', 'STOCK_NODES', 'run_stock_analysis_workflow', '_sync_facade_overrides']
