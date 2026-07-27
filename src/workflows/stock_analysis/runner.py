from __future__ import annotations

from src.workflows.stock_analysis.common import *  # noqa: F403
from src.workflows.stock_analysis.nodes import load_stock_node, load_financial_data_node, calculate_indicators_node, compare_industry_node, detect_fundamental_risks_node
from src.workflows.stock_analysis.investment import load_investment_context_node
from src.workflows.stock_analysis.llm import llm_summarize_node
from src.workflows.stock_analysis.save import save_analysis_node
from src.workflows.engine import run_workflow

STOCK_NODES: list[tuple[str, Callable[[StockAnalysisState], StockAnalysisState]]] = [
    ("LoadStockNode", load_stock_node),
    ("LoadFinancialDataNode", load_financial_data_node),
    ("CalculateIndicatorsNode", calculate_indicators_node),
    ("CompareIndustryNode", compare_industry_node),
    ("DetectFundamentalRisksNode", detect_fundamental_risks_node),
    ("LoadInvestmentContextNode", load_investment_context_node),
    ("LLMSummarizeNode", llm_summarize_node),
    ("SaveAnalysisNode", save_analysis_node),
]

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
    # Thin shell over the shared run_workflow engine (CONSOLIDATE-001 P4b). The stock-specific
    # pieces — idempotency business key, init state, the SaveAnalysisNode quality gate (inside
    # save_analysis_node), the output keys, and degrade_policy="resilient" (_degraded_nodes /
    # missing / trace) — are injected; the run-loop skeleton lives in engine.run_workflow.
    def idempotency_gate() -> dict[str, Any] | None:
        existing_report = find_existing_report_by_business_key(
            report_type="stock_analysis",
            subject_ts_code=ts_code,
            trade_date=date.today().isoformat(),
            user_id=user_id,
            account_id=account_id,
        )
        if existing_report is None:
            return None
        return {
            "ts_code": ts_code,
            "report_id": existing_report.get("report_document_id") or existing_report.get("id"),
            "legacy_report_id": existing_report.get("id"),
            "report": existing_report,
            "indicators": None,
            "fundamental_risks": None,
            "industry_peers": None,
            "llm_meta": None,
            "llm_profile_id": llm_profile_id,
            "trace": [{"node": "IdempotencyGate", "ok": True}],
        }

    init_state: StockAnalysisState = {
        "ts_code": ts_code,
        "family_id": family_id,
        "user_id": user_id,
        "account_id": account_id,
        "llm_profile_id": llm_profile_id,
        "model": model,
        "skip_llm": skip_llm,
        "trace": [],
    }

    def output_builder(state: StockAnalysisState) -> dict[str, Any]:
        report = state.get("report") or {}
        return {
            "ts_code": state.get("ts_code") or ts_code,
            "report_id": report.get("report_document_id") or report.get("id"),
            "legacy_report_id": report.get("id"),
            "report": report,
            "indicators": state.get("indicators"),
            "fundamental_risks": state.get("fundamental_risks"),
            "industry_peers": state.get("industry_peers"),
            "llm_meta": state.get("llm_meta"),
            "llm_profile_id": state.get("llm_profile_id"),
            "trace": state["trace"],
        }

    return run_workflow(
        nodes=STOCK_NODES,
        init_state=init_state,
        idempotency_gate=idempotency_gate,
        degrade_policy="resilient",
        save_node_name="SaveAnalysisNode",
        output_builder=output_builder,
        logger_label="stock_analysis workflow",
    )

__all__ = ['STOCK_NODES', 'run_stock_analysis_workflow']
