from __future__ import annotations

from datetime import date

from src.services.data_sync import data_coverage_snapshot_service
from src.services.report import report_input_snapshot_service
from src.services.ops import ops_monitoring_service
from src.workflows.stock_analysis import save as stock_save


def _stale_gate() -> dict[str, object]:
    return {
        "status": "stale",
        "grade": "DEGRADED",
        "as_of": "2026-06-16",
        "datasets": [{"dataset": "daily", "status": "stale"}],
        "reasons": ["daily:lag_days=4"],
        "stale_count": 1,
        "missing_count": 0,
    }


def test_report_input_snapshot_marks_stale_gate_as_degraded(monkeypatch):
    monkeypatch.setattr(report_input_snapshot_service, "_latest_trade_date", lambda _code: date(2026, 6, 16))
    monkeypatch.setattr(report_input_snapshot_service, "_save_snapshot", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(report_input_snapshot_service, "set_json", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        report_input_snapshot_service,
        "stock_report_input_snapshot",
        lambda *_args, **_kwargs: {
            "summary": {"current_price": 10.0},
            "inputs": {},
            "data_quality": {"ok": True, "data": {"grade": "B"}},
        },
    )
    monkeypatch.setattr(report_input_snapshot_service, "assess_required_datasets", lambda *_args, **_kwargs: _stale_gate())
    monkeypatch.setattr(
        report_input_snapshot_service,
        "_target_input_quality_gate",
        lambda **_kwargs: {
            "status": "fresh",
            "grade": "OK",
            "as_of": "2026-06-16",
            "ts_code": "000001.SZ",
            "datasets": [],
            "reasons": [],
            "stale_count": 0,
            "missing_count": 0,
        },
    )

    result = report_input_snapshot_service.refresh_report_input_snapshot("000001.SZ")

    assert result["status"] == "stale"
    assert result["grade"] == "DEGRADED"
    assert result["data_quality"]["ok"] is True
    assert result["data_quality"]["gate"]["status"] == "stale"
    assert result["data_quality"]["reasons"] == ["daily:lag_days=4"]


def test_data_coverage_snapshot_marks_stale_gate_as_degraded(monkeypatch):
    monkeypatch.setattr(data_coverage_snapshot_service, "_save_snapshot", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(data_coverage_snapshot_service, "set_json", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(data_coverage_snapshot_service, "assess_required_datasets", lambda *_args, **_kwargs: _stale_gate())
    monkeypatch.setattr(
        data_coverage_snapshot_service,
        "build_data_sync_strategy_audit",
        lambda: {
            "history_baseline": {"latest_date": "2026-06-16"},
            "datasets": [],
            "policy_count": 0,
            "status_counts": {},
            "action_counts": {},
        },
    )

    result = data_coverage_snapshot_service.refresh_data_coverage_snapshot()

    assert result["status"] == "stale"
    assert result["grade"] == "DEGRADED"
    assert result["data_quality"]["reasons"] == ["daily:lag_days=4"]


def test_stock_report_generation_marks_degraded_data_quality(monkeypatch):
    saved: dict[str, object] = {}

    def fake_save_report(**kwargs):
        saved.update(kwargs)
        return {"id": 123, "content_markdown": kwargs["content_markdown"], "sections": kwargs.get("sections")}

    monkeypatch.setattr(stock_save, "save_report", fake_save_report)
    monkeypatch.setattr(stock_save, "assess_required_datasets", lambda *_args, **_kwargs: _stale_gate())
    monkeypatch.setattr(stock_save, "stock_data_quality", lambda _code: {"items": []})

    state = stock_save.save_analysis_node(
        {
            "ts_code": "000001.SZ",
            "stock_basic": {"name": "平安银行", "industry": "银行"},
            "indicators": {"latest_close": 10.0},
            "investment_context": {"price": {"latest_trade_date": "2026-06-16"}},
            "llm_meta": {"section_validation": {"ok": False, "missing": ["当前结论"]}},
            "missing": [],
        }
    )

    assert state["report"]["grade"] == "DEGRADED"
    assert state["report"]["data_quality"]["status"] == "stale"
    assert "## 数据质量门禁" in saved["content_markdown"]
    sections = saved["sections"] or []
    gate_section = next(item for item in sections if item["key"] == "data_quality")
    assert gate_section["status"] == "degraded"


def test_stock_analysis_quality_gate_degrades_when_financial_statements_missing(monkeypatch):
    monkeypatch.setattr(
        stock_save,
        "assess_required_datasets",
        lambda *_args, **_kwargs: {
            "status": "fresh",
            "grade": "OK",
            "as_of": "2026-06-16",
            "datasets": [{"dataset": "daily", "status": "fresh"}],
            "reasons": [],
            "stale_count": 0,
            "missing_count": 0,
        },
    )
    monkeypatch.setattr(
        stock_save,
        "stock_data_quality",
        lambda _code: {
            "items": [
                {"key": "financial_indicators", "label": "财务指标", "table": "financial_indicators", "status": "OK", "latest": "2026-03-31", "age_days": 10},
                {"key": "income_statements", "label": "利润表", "table": "income_statements", "status": "FAIL", "latest": None, "age_days": None, "reason": "没有本地数据"},
                {"key": "balance_sheets", "label": "资产负债表", "table": "balance_sheets", "status": "OK", "latest": "2026-03-31", "age_days": 10},
                {"key": "cashflow_statements", "label": "现金流量表", "table": "cashflow_statements", "status": "WARN", "latest": "2025-03-31", "age_days": 442, "reason": "数据偏旧"},
            ]
        },
    )

    result = stock_save._stock_analysis_quality_gate(
        {
            "ts_code": "000001.SZ",
            "investment_context": {"price": {"latest_trade_date": "2026-06-16"}},
        }
    )

    assert result["status"] == "missing"
    assert result["grade"] == "DEGRADED"
    assert result["missing_count"] == 1
    assert result["stale_count"] == 1
    assert "income_statements:没有本地数据" in result["reasons"]
    assert "cashflow_statements:数据偏旧" in result["reasons"]
    datasets = {item["dataset"]: item for item in result["datasets"]}
    assert datasets["income_statements"]["status"] == "missing"
    assert datasets["cashflow_statements"]["status"] == "stale"


def test_ops_dashboard_exposes_data_quality_gate_verdicts(monkeypatch):
    seen: list[str] = []

    def fake_assess_data_quality(dataset: str, **_kwargs):  # P1-a：吸收 check_anomaly kwarg(dashboard 路 opt-in)
        seen.append(dataset)
        return {
            "dataset": dataset,
            "status": "stale" if dataset == "daily_basic" else "fresh",
            "latest_trade_date": "2026-06-16",
            "target_trade_date": "2026-06-16",
            "lag_days": 0,
            "coverage": {"expected": 5, "present": 5, "ratio": 1.0, "missing_dates_sample": []},
            "reasons": [],
            "thresholds": {},
        }

    monkeypatch.setattr(ops_monitoring_service, "assess_data_quality", fake_assess_data_quality)

    result = ops_monitoring_service._data_quality_gate_summary()

    assert seen == ["daily", "daily_basic", "adj_factors", "stock_fund_flow_daily", "factor_snapshots"]
    assert result["status"] == "stale"
    assert result["stale_count"] == 1
    assert result["missing_count"] == 0
    rows_by_key = {row["key"]: row for row in result["rows"]}
    assert rows_by_key["fund_flow"]["dataset"] == "stock_fund_flow_daily"
    assert rows_by_key["daily_basic"]["status"] == "stale"
