from __future__ import annotations

import logging
import re
from typing import Any

import pytest

from src.services.data_sync.task_outcome_service import ChildTaskFailed
from src.services.task_handler_parts import events


pytestmark = pytest.mark.unit

_REFERENCE_RE = re.compile(r"TASK-ERR-[A-F0-9]{32}")


def _patch_fundamental_result(
    monkeypatch: pytest.MonkeyPatch,
    *,
    sync_mode: str,
    result: dict[str, Any],
) -> None:
    target = (
        "run_fundamental_vip_ann_date_sync"
        if sync_mode == "vip_ann_date"
        else "run_fundamental_incremental_sync"
    )
    monkeypatch.setattr(events, target, lambda **_kwargs: result)
    monkeypatch.setattr(events, "is_task_cancellation_requested", lambda _task_id: False)


def _run_handler(sync_mode: str) -> dict[str, Any]:
    return events._fundamental_incremental_sync_task(71, {"sync_mode": sync_mode})


def test_vip_partial_failure_is_promoted_with_true_failed_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "sync_mode": "vip_ann_date",
        "planned_units": 4,
        "ok_count": 3,
        "failed_count": 1,
        "failed": [{"dataset": "income", "ok": False}],
        "cancelled": False,
    }
    _patch_fundamental_result(monkeypatch, sync_mode="vip_ann_date", result=result)

    with pytest.raises(ChildTaskFailed) as raised:
        _run_handler("vip_ann_date")

    assert raised.value.failed_count == 1
    assert raised.value.outcome.failed
    assert raised.value.outcome.reason == "failed_nonzero"


def test_legacy_partial_failure_uses_the_same_terminal_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "planned_units": 5,
        "ok_count": 3,
        "failed_count": 2,
        "failed": [{"ok": False}, {"ok": False}],
        "cancelled": False,
    }
    _patch_fundamental_result(monkeypatch, sync_mode="legacy", result=result)

    with pytest.raises(ChildTaskFailed) as raised:
        _run_handler("legacy")

    assert raised.value.failed_count == 2
    assert raised.value.outcome.failed


@pytest.mark.parametrize(
    ("sync_mode", "result"),
    [
        (
            "vip_ann_date",
            {
                "sync_mode": "vip_ann_date",
                "planned_units": 4,
                "ok_count": 4,
                "failed_count": 0,
                "failed": [],
                "cancelled": False,
                "sample": [{"dataset": "income", "ok": True}],
            },
        ),
        (
            "legacy",
            {
                "planned_units": 0,
                "ok_count": 0,
                "failed_count": 0,
                "results": [],
            },
        ),
        (
            "vip_ann_date",
            {"skipped": True, "reason": "Tushare missing", "sync_mode": "vip_ann_date"},
        ),
        (
            "legacy",
            {"degraded": True, "failed_count": 0, "results": [], "source": "cache"},
        ),
    ],
    ids=("all-four-green", "zero-units", "tushare-skipped", "legal-degraded"),
)
def test_success_outcomes_keep_the_exact_result_shape(
    monkeypatch: pytest.MonkeyPatch,
    sync_mode: str,
    result: dict[str, Any],
) -> None:
    _patch_fundamental_result(monkeypatch, sync_mode=sync_mode, result=result)

    returned = _run_handler(sync_mode)

    assert returned is result
    assert returned == result


def test_cancellation_remains_higher_priority_than_reported_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = {
        "sync_mode": "vip_ann_date",
        "cancelled": True,
        "failed_count": 1,
        "failed": [{"ok": False}],
    }
    cancelled: list[dict[str, Any]] = []
    _patch_fundamental_result(monkeypatch, sync_mode="vip_ann_date", result=result)
    monkeypatch.setattr(
        events,
        "mark_task_cancelled",
        lambda _task_id, *, result: cancelled.append(result),
    )
    monkeypatch.setattr(
        events,
        "classify_child_result",
        lambda *_args, **_kwargs: pytest.fail("cancelled result must not reach failure classification"),
    )

    returned = _run_handler("vip_ann_date")

    assert returned == {"cancelled": True, "result": result}
    assert cancelled == [result]


def test_runner_retries_once_then_fails_with_centralized_safe_error(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from src.workers import tasks

    raw = (
        "income failed at /Users/operator/private.csv "
        "postgresql://admin:pw@db.internal/prod SELECT token FROM secrets"
    )
    aggregate = {
        "sync_mode": "vip_ann_date",
        "planned_units": 4,
        "ok_count": 3,
        "failed_count": 1,
        "failed": [{"dataset": "income", "ok": False, "error": raw}],
        "cancelled": False,
    }
    _patch_fundamental_result(monkeypatch, sync_mode="vip_ann_date", result=aggregate)

    task = {
        "id": 81,
        "task_type": "fundamental.incremental_sync",
        "payload": {"sync_mode": "vip_ann_date"},
        "timeout_seconds": 30,
        "max_retries": 1,
    }
    retry_calls = 0
    terminal_calls: list[dict[str, Any]] = []

    monkeypatch.setattr(tasks, "get_task_run", lambda _task_id: task)
    monkeypatch.setattr(tasks, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(
        tasks,
        "mark_task_running",
        lambda _task_id, stage: {**task, "status": "running", "current_stage": stage, "deadline_at": None},
    )
    monkeypatch.setattr(tasks, "get_task_handler", lambda _task_type: events._fundamental_incremental_sync_task)
    monkeypatch.setattr(
        tasks,
        "mark_task_succeeded",
        lambda *_args, **_kwargs: pytest.fail("aggregate failure must not be persisted as succeeded"),
    )
    monkeypatch.setattr(
        tasks,
        "mark_task_cancelled",
        lambda *_args, **_kwargs: pytest.fail("aggregate was not cancelled"),
    )

    def mark_retry(_task_id: int, **kwargs: Any) -> dict[str, Any] | None:
        nonlocal retry_calls
        retry_calls += 1
        if retry_calls > 1:
            return None
        return {
            "status": "queued",
            "retry_count": 1,
            "max_retries": 1,
            "retry_delay_seconds": 0,
            **kwargs,
        }

    def mark_failed(_task_id: int, **kwargs: Any) -> dict[str, Any]:
        terminal_calls.append(kwargs)
        return {"status": "failed", **kwargs}

    monkeypatch.setattr(tasks, "mark_task_retry_queued", mark_retry)
    monkeypatch.setattr(tasks, "mark_task_failed", mark_failed)
    monkeypatch.setattr("src.infrastructure.task_queue.enqueue_task_run", lambda *_args, **_kwargs: None)
    caplog.set_level(logging.WARNING)

    retry = tasks.run_task_inline(81)
    failed = tasks.run_task_inline(81)

    assert retry["status"] == "queued"
    assert retry["retry_count"] == retry["max_retries"] == 1
    assert failed["status"] == "failed"
    assert retry["error_code"] == failed["error_code"] == "ChildTaskFailed"
    assert terminal_calls and terminal_calls[0]["allow_queued"] is False
    for public in (retry["error_summary"], failed["error_summary"]):
        reference = _REFERENCE_RE.search(public)
        assert public.startswith("Task failed unexpectedly. Reference: TASK-ERR-")
        assert reference is not None and reference.group(0) in caplog.text
        assert raw not in public
        assert "/Users" not in public
        assert "postgresql://" not in public
        assert "SELECT" not in public
        assert "token" not in public
    assert raw in caplog.text
