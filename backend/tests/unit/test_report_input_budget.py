from __future__ import annotations

from typing import Any

import pytest

from src.workflows import premarket_workflow as premarket
from src.workflows.report_input_budget import budget_markdown_prompt
from src.workflows.stock_analysis import llm as stock_llm
from src.workflows.stock_analysis import prompt_builder as stock_prompt


pytestmark = pytest.mark.unit


def test_markdown_budget_keeps_high_value_and_required_sections() -> None:
    raw = (
        "# 输入\n\n"
        "## 高价值\n" + "核心证据" * 500 + "\n\n"
        "## 长尾\nSHOULD_DROP\n\n"
        "## 输出要求\nMUST_KEEP"
    )

    prompt, meta = budget_markdown_prompt(
        raw,
        token_budget=500,
        section_priority=("高价值", "长尾"),
    )

    assert meta["degraded"] is True
    assert meta["estimated_tokens_after"] <= meta["token_budget"]
    assert "输入已裁剪" in prompt and "MUST_KEEP" in prompt
    assert "高价值" in prompt and "SHOULD_DROP" not in prompt
    assert meta["omitted_sections"] == ["长尾"]


def test_stock_full_fetched_has_list_and_per_item_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(stock_prompt, "STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET", 1_000_000)
    items = [{"news_id": index, "title": f"标题{index}" + "长" * 2_000} for index in range(6)]
    state: dict[str, Any] = {
        "ts_code": "000001.SZ",
        "investment_context": {
            "announcement_fetch": {
                "ok": True,
                "data": {"full_fetched_count": len(items), "full_fetched": items},
            }
        },
    }

    prompt = stock_prompt._build_stock_prompt(state)
    full_line = next(line for line in prompt.splitlines() if line.startswith("- full_fetched_items:"))

    assert '"news_id": 0' in full_line and '"news_id": 2' in full_line
    assert '"news_id": 3' not in full_line
    assert "…" in full_line
    assert len(full_line) <= stock_prompt.FULL_FETCHED_ITEM_LIMIT * stock_prompt.FULL_FETCHED_ITEM_CHAR_LIMIT + 100


def test_premarket_budget_trims_prompt_and_surfaces_degraded(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_chat(request):
        captured["request"] = request
        return {"content": "简报", "model": "m", "provider": "p"}

    monkeypatch.setattr(premarket, "PREMARKET_PROMPT_TOKEN_BUDGET", 900)
    monkeypatch.setattr(premarket, "llm_chat", fake_chat)
    state: dict[str, Any] = {
        "trade_date": "2026-07-15",
        "portfolio": {"name": "测试组合", "strategy": "稳健"},
        "portfolio_summary": {"position_count": 1},
        "positions_enriched": [{"ts_code": "000001.SZ", "stock_name": "平安银行"}],
        "risks": [{"title": "核心风险", "impact_level": "HIGH", "sentiment": "NEGATIVE"}],
        "global_news": [{"title": "长尾" * 20_000, "source": "wire"}],
    }

    premarket.generate_report_node(state)

    budget = state["prompt_budget"]
    assert budget["degraded"] is True
    assert budget["estimated_tokens_after"] <= budget["token_budget"]
    assert "输入已裁剪" in captured["request"].prompt
    assert "核心风险" in captured["request"].prompt
    assert state["llm_meta"]["input_degraded"] is True
    assert state["llm_meta"]["degraded"] is True


def test_stock_analysis_budget_trims_and_marks_llm_node_degraded(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_chat(request):
        captured["request"] = request
        return {"content": "正文", "model": "m", "provider": "p"}

    monkeypatch.setattr(stock_prompt, "STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET", 1_500)
    monkeypatch.setattr(stock_llm, "llm_chat", fake_chat)
    monkeypatch.setattr(stock_llm, "_ensure_stock_llm_sections", lambda content: (content, {"ok": True, "missing": []}))
    state: dict[str, Any] = {
        "ts_code": "000001.SZ",
        "stock_basic": {"name": "平安银行", "industry": "银行"},
        "investment_context": {
            "factor_snapshot": {
                "ok": True,
                "data": {
                    "factors": [{"key": "quality", "label": "质量", "evidence": "证据" * 50_000}],
                    "summary": {},
                },
            }
        },
    }

    stock_llm.llm_summarize_node(state)

    assert state["prompt_budget"]["degraded"] is True
    assert state["prompt_budget"]["estimated_tokens_after"] <= 1_500
    assert "## 输出要求" in captured["request"].prompt
    assert state["llm_meta"]["input_degraded"] is True
    assert state["llm_meta"]["degraded"] is True
    assert state["_degraded_nodes"]["LLMSummarizeNode"].startswith("输入已裁剪")
