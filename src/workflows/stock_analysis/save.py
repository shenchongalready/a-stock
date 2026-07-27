from __future__ import annotations

from datetime import date

from src.services.data_sync.data_quality_gate_service import assess_required_datasets
from src.services.stock.stock_data_quality_service import stock_data_quality
from src.workflows.stock_analysis.common import *  # noqa: F403
from src.workflows.stock_analysis.decision import _compose_stock_markdown, _stock_report_structured_fields


FINANCIAL_QUALITY_KEYS = {
    "financial_indicators",
    "income_statements",
    "balance_sheets",
    "cashflow_statements",
}


def save_analysis_node(state: StockAnalysisState) -> StockAnalysisState:
    basic = state.get("stock_basic") or {}
    ts_code = state["ts_code"]
    state["data_quality"] = _stock_analysis_quality_gate(state)
    content = _compose_stock_markdown(state)
    structured = _stock_report_structured_fields(state)
    report = save_report(
        report_type="stock_analysis",
        title=f"个股分析 - {ts_code} {basic.get('name') or ''}",
        content_markdown=content,
        family_id=state.get("family_id"),
        user_id=state.get("user_id"),
        account_id=state.get("account_id"),
        directory="stock",
        filename_hint=f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{ts_code.replace('.', '_')}",
        **structured,
    )
    report["grade"] = (state.get("data_quality") or {}).get("grade")
    report["data_quality"] = state.get("data_quality")
    state["report"] = report
    return state

def _stock_analysis_quality_gate(state: StockAnalysisState) -> dict[str, Any]:
    context = state.get("investment_context") or {}
    price = context.get("price") or {}
    as_of = price.get("latest_trade_date") or date.today()
    market_gate = assess_required_datasets(
        ["daily", "daily_basic", "adj_factors", "factor_snapshots"],
        as_of=as_of,
    )
    financial_gate = _stock_financial_quality_gate(state["ts_code"], as_of=as_of)
    return _merge_quality_gates(market_gate, financial_gate)


def _stock_financial_quality_gate(ts_code: str, *, as_of: date | str) -> dict[str, Any]:
    quality = stock_data_quality(ts_code)
    items = [item for item in quality.get("items") or [] if item.get("key") in FINANCIAL_QUALITY_KEYS]
    missing = [item for item in items if item.get("status") == "FAIL"]
    stale = [item for item in items if item.get("status") == "WARN"]
    status = "missing" if missing else ("stale" if stale else "fresh")
    reasons: list[str] = []
    for item in missing + stale:
        reasons.append(f"{item.get('key')}:{item.get('reason') or item.get('status')}")
    datasets = [
        {
            "dataset": item.get("key"),
            "status": "missing" if item.get("status") == "FAIL" else "stale" if item.get("status") == "WARN" else "fresh",
            "latest_trade_date": item.get("latest"),
            "target_trade_date": None,
            "lag_days": item.get("age_days"),
            "coverage": {"expected": 1, "present": 0 if item.get("status") == "FAIL" else 1, "ratio": 0.0 if item.get("status") == "FAIL" else 1.0, "missing_dates_sample": []},
            "reasons": [item.get("reason")] if item.get("status") in {"FAIL", "WARN"} else [],
            "thresholds": {"source": "stock_data_quality"},
            "label": item.get("label"),
            "table": item.get("table"),
            "target_kind": "financial",
            "source": "stock_data_quality",
        }
        for item in items
    ]
    return {
        "status": status,
        "grade": "DEGRADED" if status in {"stale", "missing"} else "OK",
        "as_of": str(as_of),
        "datasets": datasets,
        "reasons": reasons,
        "stale_count": len(stale),
        "missing_count": len(missing),
        "source": "stock_data_quality",
    }


def _merge_quality_gates(*gates: dict[str, Any]) -> dict[str, Any]:
    statuses = [gate.get("status") for gate in gates]
    status = "missing" if "missing" in statuses else ("stale" if "stale" in statuses else "fresh")
    return {
        "status": status,
        "grade": "DEGRADED" if status in {"stale", "missing"} else "OK",
        "as_of": next((gate.get("as_of") for gate in gates if gate.get("as_of")), date.today().isoformat()),
        "datasets": [item for gate in gates for item in (gate.get("datasets") or [])],
        "reasons": [reason for gate in gates for reason in (gate.get("reasons") or [])],
        "stale_count": sum(int(gate.get("stale_count") or 0) for gate in gates),
        "missing_count": sum(int(gate.get("missing_count") or 0) for gate in gates),
    }

__all__ = ['save_analysis_node', '_stock_analysis_quality_gate']
