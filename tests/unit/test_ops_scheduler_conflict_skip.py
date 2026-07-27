from __future__ import annotations

import copy
import json
import logging
from typing import Any, Callable

import pytest

from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.schedulers import jobs
from src.services.data_sync import scheduler_service
from src.services.data_sync.task_run_creation_service import TaskRunRecord


pytestmark = pytest.mark.unit


def _stable_checksum(rows: list[dict[str, Any]]) -> str:
    return json.dumps(rows, sort_keys=True, separators=(",", ":"), default=str)


@pytest.mark.parametrize(
    ("job_name", "handler", "args", "task_type", "existing_task_id"),
    [
        (
            "morning_adj_factor_sync",
            jobs.job_morning_adj_factor_sync,
            {},
            "market.incremental_sync",
            701,
        ),
        (
            "rss_track_sync",
            jobs.job_rss_track_sync,
            {"limit_per_source": 6, "interval_minutes": 120},
            "news.incremental_sync",
            702,
        ),
    ],
)
def test_scheduler_canonical_conflict_is_one_attempt_ok_skip_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    job_name: str,
    handler: Callable[[dict[str, Any]], dict[str, Any]],
    args: dict[str, Any],
    task_type: str,
    existing_task_id: int,
) -> None:
    active_rows = [
        {
            "id": existing_task_id,
            "task_type": task_type,
            "status": "running",
            "payload": {"canonical": "different"},
        }
    ]
    before_rows = copy.deepcopy(active_rows)
    before_checksum = _stable_checksum(active_rows)
    create_calls: list[dict[str, Any]] = []
    broker_calls: list[int] = []
    failed_calls: list[tuple[Any, ...]] = []
    recorded: list[dict[str, Any]] = []

    def conflict(**kwargs: Any) -> dict[str, Any]:
        create_calls.append(kwargs)
        raise TaskConcurrencyConflict(task_type=task_type, existing_task_id=existing_task_id)

    monkeypatch.setattr(jobs, "create_task_run", conflict)
    monkeypatch.setattr(jobs, "enqueue_task_run", lambda task_id: broker_calls.append(task_id))
    monkeypatch.setattr(jobs, "mark_task_failed", lambda *values, **_kwargs: failed_calls.append(values))
    monkeypatch.setattr(scheduler_service, "_record_run", lambda **kwargs: recorded.append(kwargs) or {"id": 1})
    if job_name == "morning_adj_factor_sync":
        monkeypatch.setattr(jobs.config_service, "is_system_tushare_configured", lambda: True)
        monkeypatch.setattr(
            jobs,
            "build_morning_adj_factor_decision",
            lambda: {
                "should_queue": True,
                "payload": {"datasets": ["adj_factor"], "target_date": "2026-07-23"},
                "idempotency_suffix": "20260723",
            },
        )

    job = scheduler_service.JobDefinition(
        name=job_name,
        handler=handler,
        args=args,
        max_retries=1,
    )
    with caplog.at_level(logging.ERROR):
        result = scheduler_service._execute_job(job, "cron")

    expected_result = {
        "queued": False,
        "skipped": True,
        "reason": "single_flight_conflict",
        "existing_task_id": existing_task_id,
    }
    assert result == {
        "job": job_name,
        "ok": True,
        "log_id": 1,
        "attempt_count": 1,
        "result": expected_result,
    }
    assert len(create_calls) == 1
    assert create_calls[0]["task_type"] == task_type
    assert recorded[0]["status"] == "OK"
    assert recorded[0]["attempt_count"] == 1
    assert recorded[0]["result_payload"] == expected_result
    assert recorded[0]["error_message"] is None
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert active_rows == before_rows
    assert _stable_checksum(active_rows) == before_checksum
    assert broker_calls == []
    assert failed_calls == []


def test_scheduler_same_canonical_reuse_and_healthy_dispatch_are_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker_calls: list[int] = []
    records = iter(
        [
            TaskRunRecord(
                {"id": 801, "status": "running", "task_type": "news.incremental_sync"},
                created=False,
                reuse_reason="single_flight_active",
            ),
            TaskRunRecord(
                {"id": 802, "status": "queued", "task_type": "news.incremental_sync"},
                created=True,
            ),
        ]
    )
    monkeypatch.setattr(jobs, "create_task_run", lambda **_kwargs: next(records))
    monkeypatch.setattr(
        jobs,
        "enqueue_task_run",
        lambda task_id: broker_calls.append(task_id) or {"message_id": f"message-{task_id}"},
    )

    reused = jobs._enqueue_scheduler_task(
        task_type="news.incremental_sync",
        payload={"sources": ["rss_track"]},
        idempotency_key="scheduler:reuse",
    )
    created = jobs._enqueue_scheduler_task(
        task_type="news.incremental_sync",
        payload={"sources": ["rss_track"]},
        idempotency_key="scheduler:create",
    )

    assert reused["queued"] is False
    assert reused["skipped"] is True
    assert reused["reason"] == "single_flight_active"
    assert reused["existing_task_id"] == 801
    assert created["queued"] is True
    assert created["skipped"] is False
    assert created["dispatch"] == {"message_id": "message-802"}
    assert broker_calls == [802]


def test_scheduler_non_concurrency_exception_remains_failed_and_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0
    recorded: list[dict[str, Any]] = []

    def fail(**_kwargs: Any) -> dict[str, Any]:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(jobs, "create_task_run", fail)
    monkeypatch.setattr(scheduler_service.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(scheduler_service, "_record_run", lambda **kwargs: recorded.append(kwargs) or {"id": 9})
    job = scheduler_service.JobDefinition(
        name="ordinary_failure",
        handler=lambda _args: jobs._enqueue_scheduler_task(
            task_type="news.incremental_sync",
            payload={},
            idempotency_key="scheduler:ordinary-failure",
        ),
        max_retries=1,
    )

    result = scheduler_service._execute_job(job, "cron")

    assert result["ok"] is False
    assert result["attempt_count"] == 2
    assert "RuntimeError: database unavailable" in result["error"]
    assert attempts == 2
    assert recorded[0]["status"] == "FAILED"
    assert recorded[0]["attempt_count"] == 2
    assert recorded[0]["result_payload"] is None
