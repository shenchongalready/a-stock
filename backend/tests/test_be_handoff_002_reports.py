from __future__ import annotations

from src.services.account import account_report_service
from src.workflows import stock_analysis_workflow


def test_be_handoff_002_reports_support_ts_code_filter(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_fetch_all(sql: str, params: dict[str, object]):
        calls.append((sql, params))
        return []

    monkeypatch.setattr(account_report_service, "fetch_all", fake_fetch_all)

    rows = account_report_service.list_user_reports(
        7,
        report_type="stock_analysis",
        ts_code="000001.sz",
        limit=20,
    )

    assert rows == []
    sql, params = calls[0]
    assert "UPPER(subject_ts_code) = :ts_code" in sql
    assert params["report_type"] == "stock_analysis"
    assert params["ts_code"] == "000001.SZ"


def test_be_handoff_002_report_detail_returns_structured_fields_and_missing_reason(monkeypatch) -> None:
    def fake_fetch_one(sql: str, params: dict[str, object]):
        assert "sections" in sql
        assert params == {"report_id": 42, "user_id": 7}
        return {
            "id": 42,
            "legacy_report_id": 1001,
            "user_id": 7,
            "account_id": None,
            "report_type": "stock_analysis",
            "title": "个股分析 - 000001.SZ 平安银行",
            "content_markdown": "# report",
            "file_path": "reports/stock/report.md",
            "status": "READY",
            "generated_at": "2026-06-16T10:00:00",
            "created_at": "2026-06-16T10:00:00",
            "updated_at": "2026-06-16T10:00:00",
            "subject_ts_code": "000001.SZ",
            "sections": [
                {
                    "key": "current_conclusion",
                    "title": "当前结论",
                    "content": "持有",
                    "status": "ok",
                    "missing_reason": None,
                },
                {
                    "key": "data_gaps",
                    "title": "数据缺口",
                    "content": "N/A",
                    "status": "missing",
                    "missing_reason": "LLM output missing required section; system auto-filled N/A",
                },
            ],
            "citations": [
                {
                    "source_type": "market_data",
                    "title": "000001.SZ daily quote and valuation inputs",
                    "url": None,
                    "object_asset_id": None,
                    "time": "2026-06-16",
                    "confidence": None,
                }
            ],
            "confidence": None,
            "model": "gpt-test",
            "audit_id": "11",
            "external_audit_id": "22",
            "missing_sections": ["数据缺口"],
        }

    monkeypatch.setattr(account_report_service, "fetch_one", fake_fetch_one)

    detail = account_report_service.get_user_report(7, 42)

    assert detail is not None
    assert detail["subject_ts_code"] == "000001.SZ"
    assert detail["model"] == "gpt-test"
    assert detail["audit_id"] == "11"
    assert detail["external_audit_id"] == "22"
    assert len(detail["sections"]) == 9
    current = next(item for item in detail["sections"] if item["key"] == "current_conclusion")
    missing = next(item for item in detail["sections"] if item["key"] == "data_gaps")
    legacy_missing = next(item for item in detail["sections"] if item["key"] == "factor_effectiveness")
    assert current["content"] == "持有"
    assert missing["status"] == "missing"
    assert missing["missing_reason"] == "LLM output missing required section; system auto-filled N/A"
    assert legacy_missing["missing_reason"] == "structured report fields were not recorded for this legacy report"
    assert detail["citations"][0]["source_type"] == "market_data"


def test_be_handoff_002_stock_analysis_result_exposes_refresh_report_id(monkeypatch) -> None:
    def fake_node(state):
        state["report"] = {"id": 1001, "report_document_id": 42}
        return state

    monkeypatch.setattr(stock_analysis_workflow, "STOCK_NODES", [("FakeSave", fake_node)])

    result = stock_analysis_workflow.run_stock_analysis_workflow(ts_code="000001.SZ", user_id=7)

    assert result["report_id"] == 42
    assert result["legacy_report_id"] == 1001
