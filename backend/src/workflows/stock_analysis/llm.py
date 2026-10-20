from __future__ import annotations

from src.workflows.stock_analysis.common import *  # noqa: F403
from src.workflows.stock_analysis.llm_sections import _ensure_stock_llm_sections, _validate_stock_llm_sections
from src.workflows.stock_analysis.prompt_builder import STOCK_ANALYSIS_SYSTEM_PROMPT, _build_stock_prompt
from src.workflows.stock_analysis.formatting import _llm_degradation_reason

def llm_summarize_node(state: StockAnalysisState) -> StockAnalysisState:
    prompt = _build_stock_prompt(state)
    state["llm_user_prompt"] = prompt
    if state.get("skip_llm"):
        state["llm_content"] = None
        state["llm_meta"] = {
            "skipped": True,
            "input_degraded": bool((state.get("prompt_budget") or {}).get("degraded")),
            "degraded": bool((state.get("prompt_budget") or {}).get("degraded")),
            "degraded_reason": (state.get("prompt_budget") or {}).get("reason"),
            "prompt_budget": state.get("prompt_budget") or {},
        }
        return state
    request = LLMChatRequest(
        task_type="stock_analysis",
        prompt=prompt,
        temperature=0.2,
        max_tokens=1300,
        family_id=state.get("family_id"),
        user_id=state.get("user_id"),
        llm_profile_id=state.get("llm_profile_id"),
        model=state.get("model"),
        system=STOCK_ANALYSIS_SYSTEM_PROMPT,
    )
    try:
        result = llm_chat(request)
        llm_content, section_validation = _ensure_stock_llm_sections(result.get("content"))
        state["llm_content"] = llm_content
        input_budget = state.get("prompt_budget") or {}
        input_degraded = bool(input_budget.get("degraded"))
        input_reason = input_budget.get("reason")
        if not section_validation.get("ok"):
            reason = _llm_degradation_reason(section_validation)
            state.setdefault("missing", []).append({"node": "LLMSummarizeNode", "reason": reason})
            state.setdefault("_degraded_nodes", {})["LLMSummarizeNode"] = reason
        if input_degraded:
            state.setdefault("missing", []).append({"node": "PromptInputBudget", "reason": input_reason})
            state.setdefault("_degraded_nodes", {})["LLMSummarizeNode"] = input_reason
        provider_degraded = bool(result.get("llm_degraded"))
        degraded_reasons = [reason for reason in (result.get("degraded_reason"), input_reason) if reason]
        state["llm_meta"] = {
            "model": result.get("model"),
            "provider": result.get("provider"),
            "usage": result.get("usage"),
            "latency_ms": result.get("latency_ms"),
            "audit_id": result.get("audit_id"),
            "external_audit_id": result.get("external_audit_id"),
            "profile_id": result.get("profile_id"),
            "profile_name": result.get("profile_name"),
            "llm_degraded": provider_degraded,
            "input_degraded": input_degraded,
            "degraded": provider_degraded or input_degraded or not section_validation.get("ok"),
            "degraded_reason": "；".join(degraded_reasons) or None,
            "prompt_budget": input_budget,
            "section_validation": section_validation,
        }
    except LLMClientError as exc:
        logger.warning("stock_analysis LLM 失败: %s", exc)
        state["llm_content"] = None
        validation = _validate_stock_llm_sections(None)
        reason = f"LLM 调用失败：{str(exc)[:160]}"
        state.setdefault("missing", []).append({"node": "LLMSummarizeNode", "reason": reason})
        state.setdefault("_degraded_nodes", {})["LLMSummarizeNode"] = reason
        state["llm_meta"] = {
            "error": str(exc),
            "degraded": True,
            "degraded_reason": str(exc),
            "input_degraded": bool((state.get("prompt_budget") or {}).get("degraded")),
            "prompt_budget": state.get("prompt_budget") or {},
            "section_validation": validation,
        }
    return state

__all__ = ['llm_summarize_node']
