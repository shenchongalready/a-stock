from src.services.providers.eastmoney_research_service import ResearchItem, build_research_pdf_consensus
from src.services.portfolio.position_sizing_service import generate_position_suggestions
from src.infrastructure.llm_client import LLMClientError
from src.workflows.stock_analysis_workflow import _ensure_stock_llm_sections, _validate_stock_llm_sections, llm_summarize_node


def test_position_suggestions_include_real_cash_adjustment() -> None:
    exposure = {
        "portfolio_id": None,
        "account_id": 1,
        "scope": "account",
        "total_market_value": 80_000.0,
        "current_cash": 20_000.0,
        "total_assets": 100_000.0,
        "current_cash_ratio": 0.20,
        "current_equity_ratio": 0.80,
        "cash_flow_summary": {"net": 20_000.0},
        "asset_allocation": {
            "stock_market_value": 80_000.0,
            "cash": 20_000.0,
            "total_assets": 100_000.0,
            "stock_ratio": 0.80,
            "cash_ratio": 0.20,
        },
        "market_regime": {"market_phase": "weak", "label": "弱势"},
        "risk_level": "MEDIUM",
        "confidence": {"score": 100},
        "industry_exposure": [{"industry": "银行", "weight": 0.5}],
        "position_factor_details": [
            {
                "ts_code": "000001.SZ",
                "stock_name": "平安银行",
                "industry": "银行",
                "weight": 1.0,
                "composite_score": 55,
                "scores": {"quality": 55, "momentum": 50, "valuation": 60, "event": 40},
                "missing_factors": [],
            }
        ],
        "risk_flags": [],
        "risk_explanations": [],
    }

    result = generate_position_suggestions(exposure=exposure)

    assert result["cash"]["current_cash"] == 20_000.0
    assert result["cash"]["total_assets"] == 100_000.0
    assert result["cash"]["suggested_cash_ratio"] == 0.48
    assert result["cash"]["suggested_cash_amount"] == 48_000.0
    assert result["cash"]["cash_adjustment_amount"] == 28_000.0
    assert result["summary"]["cash_adjustment_amount"] == 28_000.0


def test_research_pdf_consensus_aggregates_targets_and_forecasts(monkeypatch) -> None:
    items = [
        ResearchItem("A1", "报告1", "机构A", None, "2026-01-01", "买入", "维持", "000001.SZ", "平安银行", "银行", 10, 100, "u1", None),
        ResearchItem("A2", "报告2", "机构B", None, "2026-01-02", "增持", "上调", "000001.SZ", "平安银行", "银行", 12, 120, "u2", None),
    ]

    def fake_analyze(info_code, max_pages=10, max_chars=25_000):
        target = 10.0 if info_code == "A1" else 12.0
        return {
            "parser_available": True,
            "text_chars": 1000,
            "warnings": [],
            "insights": {
                "has_structured_numbers": True,
                "target_prices": [{"target_price_low": target, "target_price_high": target + 1, "context": "目标价"}],
                "eps_forecasts": [{"metric": "eps", "year": 2026, "value": target / 10, "context": "EPS"}],
                "net_profit_forecasts": [],
                "pe_forecasts": [],
            },
        }

    monkeypatch.setattr("src.services.providers.eastmoney_research_service.analyze_research_pdf", fake_analyze)

    result = build_research_pdf_consensus(items, max_reports=2)

    assert result["pdf_parse"]["parsed"] == 2
    assert result["target_price_consensus"]["count"] == 2
    assert result["target_price_consensus"]["low"] == 10.0
    assert result["target_price_consensus"]["high"] == 13.0
    assert result["forecast_consensus"]["eps"][0]["avg_value"] == 1.1
    assert result["forecast_consensus"]["eps"][0]["count"] == 2


def test_stock_llm_section_validation_detects_missing_sections() -> None:
    placeholder = "\n".join(
        f"## {section}\nN/A"
        for section in [
            "当前结论",
            "置信度",
            "关键驱动",
            "反向风险",
            "数据缺口",
            "未来 3/5/10 个交易日观察点",
            "仓位建议",
            "事件验证结论",
            "因子有效性结论",
        ]
    )
    placeholder_result = _validate_stock_llm_sections(placeholder)
    assert placeholder_result["ok"] is False
    assert set(placeholder_result["missing"]) == set(
        [
            "当前结论",
            "置信度",
            "关键驱动",
            "反向风险",
            "数据缺口",
            "未来 3/5/10 个交易日观察点",
            "仓位建议",
            "事件验证结论",
            "因子有效性结论",
        ]
    )

    valid = "\n".join(
        f"## {section}\n这是一段足够具体的内容，包含数据缺口、证据和条件判断。"
        for section in [
            "当前结论",
            "置信度",
            "关键驱动",
            "反向风险",
            "数据缺口",
            "未来 3/5/10 个交易日观察点",
            "仓位建议",
            "事件验证结论",
            "因子有效性结论",
        ]
    )
    assert _validate_stock_llm_sections(valid)["ok"] is True

    missing = valid.replace("## 仓位建议\n这是一段足够具体的内容，包含数据缺口、证据和条件判断。", "")
    result = _validate_stock_llm_sections(missing)

    assert result["ok"] is False
    assert "仓位建议" in result["missing"]


def test_df1_stock_llm_empty_na_and_refusal_are_degraded() -> None:
    empty_text, empty_validation = _ensure_stock_llm_sections("")
    assert empty_text == ""
    assert empty_validation["ok"] is False

    refusal = "抱歉，我无法基于这些资料提供分析。"
    _patched, refusal_validation = _ensure_stock_llm_sections(refusal)
    assert refusal_validation["ok"] is False
    assert refusal_validation["refusal"] is True

    only_titles = "\n".join(f"## {section}\n" for section in _validate_stock_llm_sections("x")["missing"])
    _patched, title_validation = _ensure_stock_llm_sections(only_titles)
    assert title_validation["ok"] is False
    assert title_validation["missing"]


def test_df1_stock_llm_exception_marks_degraded_trace(monkeypatch) -> None:
    def fail_chat(_request):
        raise LLMClientError("provider refused")

    monkeypatch.setattr("src.workflows.stock_analysis_workflow.llm_chat", fail_chat)
    state = llm_summarize_node({"ts_code": "000001.SZ", "trace": []})

    assert state["llm_content"] is None
    assert state["llm_meta"]["section_validation"]["ok"] is False
    assert state["_degraded_nodes"]["LLMSummarizeNode"]
    assert any(item["node"] == "LLMSummarizeNode" for item in state["missing"])
