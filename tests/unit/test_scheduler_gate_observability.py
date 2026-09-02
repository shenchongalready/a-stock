from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from src.infrastructure import metrics
from src.services.data_sync import data_freshness_service, scheduler_decision_service
from src.schedulers import jobs


pytestmark = pytest.mark.unit


def _gate(*, should_queue: bool, day: str = "2026-09-02") -> dict[str, Any]:
    return {
        "should_queue": should_queue,
        "reason": "ready" if should_queue else "required_market_data_missing",
        "now": f"{day}T23:00:00",
        "target_trade_date": "2026-09-01" if should_queue else None,
        "required_datasets": ["daily", "daily_basic", "adj_factors"],
        "latest": {"daily": "2026-09-01", "daily_basic": None, "adj_factors": "2026-09-01"},
    }


def test_gate_decision_is_persisted_and_queued_metric_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        scheduler_decision_service,
        "create_task_run",
        lambda **kwargs: {"id": 31, "status": "queued", **kwargs},
    )
    monkeypatch.setattr(scheduler_decision_service, "task_run_should_dispatch", lambda _task: True)
    monkeypatch.setattr(scheduler_decision_service, "mark_task_running", lambda *_args, **_kwargs: {"id": 31})
    monkeypatch.setattr(
        scheduler_decision_service,
        "mark_task_succeeded",
        lambda task_id, result: {"id": task_id, "status": "succeeded", "result": result},
    )
    observed: list[tuple[str, str, str]] = []
    monkeypatch.setattr(scheduler_decision_service, "record_scheduler_gate_decision", lambda *args: observed.append(args))

    result = scheduler_decision_service.record_postmarket_gate_decision(
        expected_task="market.research_snapshot_pipeline",
        gate=_gate(should_queue=True),
    )

    assert result["task_run_id"] == 31
    assert result["decision"] == "queued"
    assert result["reason"] == "ready"
    assert observed == [("market.research_snapshot_pipeline", "queued", "ready")]


def test_postmarket_gate_wires_persistent_audit_for_expected_task(monkeypatch: pytest.MonkeyPatch) -> None:
    decision = {
        "kind": "postmarket_followup_gate",
        "should_queue": False,
        "reason": "required_market_data_missing",
        "now": "2026-09-02T23:00:00",
        "required_datasets": ["daily"],
        "latest": {"daily": None},
        "target_trade_date": None,
    }
    monkeypatch.setattr(jobs, "build_postmarket_followup_decision", lambda **_kwargs: decision)
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        jobs,
        "record_postmarket_gate_decision",
        lambda **kwargs: captured.append(kwargs) or {"task_run_id": 99, "decision": "skipped"},
    )
    result = jobs._postmarket_followup_gate(
        {"__expected_task": "factor.history_backfill"},
        required_datasets=["daily"],
    )
    assert result["skipped"] is True
    assert result["gate_audit"] == {"task_run_id": 99, "decision": "skipped"}
    assert captured == [{"expected_task": "factor.history_backfill", "gate": decision}]


def test_second_consecutive_skipped_round_emits_deduplicated_outlet_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        scheduler_decision_service,
        "create_task_run",
        lambda **kwargs: {"id": 32, "status": "queued", **kwargs},
    )
    monkeypatch.setattr(scheduler_decision_service, "task_run_should_dispatch", lambda _task: True)
    monkeypatch.setattr(scheduler_decision_service, "mark_task_running", lambda *_args, **_kwargs: {"id": 32})
    monkeypatch.setattr(
        scheduler_decision_service,
        "mark_task_succeeded",
        lambda task_id, result: {"id": task_id, "status": "succeeded", "result": result},
    )
    monkeypatch.setattr(scheduler_decision_service, "record_scheduler_gate_decision", lambda *_args: None)
    reads = iter(
        [
            {"result": {"decision": "skipped", "decision_date": "2026-09-01"}},
            None,
        ]
    )
    monkeypatch.setattr(scheduler_decision_service, "fetch_one", lambda *_args, **_kwargs: next(reads))
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        scheduler_decision_service,
        "notify",
        lambda **kwargs: sent.append(kwargs) or [{"ok": True, "log_id": 9}],
    )

    result = scheduler_decision_service.record_postmarket_gate_decision(
        expected_task="risk_model.daily_backfill",
        gate=_gate(should_queue=False),
    )

    assert result["decision"] == "skipped"
    assert result["alert"]["deduplicated"] is False
    assert sent[0]["payload"]["event_type"] == "scheduler.expected_task_missing"
    assert sent[0]["payload"]["previous_decision_date"] == "2026-09-01"


def test_freshness_probe_records_latest_cardinality_and_unknown_without_fabrication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def fetch(_sql: str) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("table unavailable")
        return {"latest_date": date(2026, 9, 1), "row_count": 5524}

    observed: list[tuple[str, int | None, int | None]] = []
    monkeypatch.setattr(data_freshness_service, "fetch_one", fetch)
    monkeypatch.setattr(
        data_freshness_service,
        "record_derived_data_freshness",
        lambda name, *, latest_ordinal, row_count: observed.append((name, latest_ordinal, row_count)),
    )
    result = data_freshness_service.collect_derived_data_freshness()
    assert result["status"] == "partial"
    assert result["datasets"]["factor_snapshot_documents"]["row_count"] == 5524
    assert result["datasets"]["factor_snapshots"] == {
        "latest_date": None,
        "row_count": None,
        "status": "unknown",
        "error_type": "RuntimeError",
    }
    assert ("factor_snapshots", None, None) in observed


def test_metrics_snapshot_exposes_gate_counter_and_freshness_gauges() -> None:
    registry = metrics.MetricsRegistry(role="scheduler")
    monkey = pytest.MonkeyPatch()
    monkey.setattr(metrics, "_REGISTRY", registry)
    try:
        metrics.record_scheduler_gate_decision("factor.history_backfill", "skipped", "missing")
        metrics.record_derived_data_freshness(
            "factor_returns",
            latest_ordinal=date(2026, 9, 1).toordinal(),
            row_count=11,
        )
        snapshot = registry.snapshot()
    finally:
        monkey.undo()
    assert snapshot["counters"]["scheduler_gate_decisions"][0]["value"] == 1
    assert snapshot["gauges"]["derived_data_row_count"][0]["value"] == 11.0
