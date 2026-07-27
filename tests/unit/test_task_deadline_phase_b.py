from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from src.infrastructure.task_execution_context import (
    TaskCancellationRequested,
    TaskDeadlineExceeded,
    task_checkpoint,
    task_deadline_context,
)


pytestmark = pytest.mark.unit


@dataclass
class FakeClock:
    value: datetime

    def __call__(self) -> datetime:
        return self.value


def _deadline_context(clock: FakeClock):  # noqa: ANN202 - context manager helper
    return task_deadline_context(
        task_id=91,
        deadline_at=datetime(2026, 7, 16, 10, 1, tzinfo=timezone.utc),
        cleanup_grace_seconds=10,
        cancellation_check=lambda: False,
        clock=clock,
    )


def _expire(clock: FakeClock) -> None:
    clock.value = datetime(2026, 7, 16, 10, 0, 50, tzinfo=timezone.utc)


def test_checkpoint_uses_deadline_minus_cleanup_grace_with_fake_clock() -> None:
    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 49, tzinfo=timezone.utc))

    with _deadline_context(clock):
        task_checkpoint("before cutoff")
        _expire(clock)
        with pytest.raises(TaskDeadlineExceeded) as error:
            task_checkpoint("at cutoff")

    assert error.value.stage == "at cutoff"
    assert error.value.cutoff_at == clock.value


def test_checkpoint_detects_cancellation() -> None:
    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    with task_deadline_context(
        task_id=91,
        deadline_at=None,
        cancellation_check=lambda: True,
        cancellation_poll_interval_seconds=0,
        clock=clock,
    ), pytest.raises(TaskCancellationRequested):
        task_checkpoint("cancelled")


def test_checkpoint_throttles_shared_cancellation_reads() -> None:
    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    reads: list[str] = []

    with task_deadline_context(
        task_id=91,
        deadline_at=None,
        cancellation_check=lambda: reads.append("db") or False,
        cancellation_poll_interval_seconds=60,
        clock=clock,
    ):
        task_checkpoint("one")
        task_checkpoint("two")

    assert reads == ["db"]


def test_runner_marks_deadline_failed_without_retry_or_success(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.workers import tasks

    task = {
        "id": 12,
        "task_type": "news.incremental_sync",
        "payload": {},
        "timeout_seconds": 60,
    }
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(tasks, "get_task_run", lambda _task_id: task)
    monkeypatch.setattr(tasks, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(
        tasks,
        "mark_task_running",
        lambda _task_id, stage: {
                **task,
                "status": "running",
                # Cooperative cutoff (deadline - 30s grace) has passed while the
                # real deadline still leaves enough budget to persist FAILED.
                "deadline_at": datetime.now(timezone.utc) + timedelta(seconds=1),
            },
    )
    monkeypatch.setattr(tasks, "get_task_handler", lambda _task_type: lambda _task_id, _payload: {"ok": True})
    monkeypatch.setattr(
        tasks,
        "mark_task_failed",
        lambda _task_id, **kwargs: calls.append(("failed", kwargs)) or {"status": "failed", **kwargs},
    )
    monkeypatch.setattr(
        tasks,
        "mark_task_retry_queued",
        lambda *_args, **_kwargs: calls.append(("retry", None)) or None,
    )
    monkeypatch.setattr(
        tasks,
        "mark_task_succeeded",
        lambda *_args, **_kwargs: calls.append(("succeeded", None)) or {},
    )

    result = tasks.run_task_inline(12)

    assert result["status"] == "failed"
    assert result["error_code"] == "TASK_DEADLINE_EXCEEDED"
    assert [name for name, _ in calls] == ["failed"]


def test_news_incremental_stops_before_first_item_persist(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services.news import sync as news_sync

    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    writes: list[str] = []
    provider = SimpleNamespace(
        fetch=lambda **_kwargs: [SimpleNamespace(url="u", title="t", source="fake")]
    )
    monkeypatch.setattr(news_sync, "_build_provider", lambda _name: provider)
    monkeypatch.setattr(news_sync, "save_news_item", lambda _item, **_kwargs: writes.append("news") or {"inserted": True})

    def checkpoint(stage: str) -> None:
        if stage.endswith(".fetched"):
            _expire(clock)
        task_checkpoint(stage)

    with _deadline_context(clock), pytest.raises(TaskDeadlineExceeded):
        news_sync.sync_news(sources=["fake"], track_batch=False, checkpoint=checkpoint)

    assert writes == []


@pytest.mark.parametrize(
    ("module_name", "handler_name"),
    [
        ("src.services.task_handler_parts.news", "_news_event_ingest_task"),
        ("src.services.task_handler_parts.reports", "_report_event_driven_task"),
    ],
)
def test_event_ingest_and_report_handlers_stop_workflow_business_writes(
    monkeypatch: pytest.MonkeyPatch,
    module_name: str,
    handler_name: str,
) -> None:
    module = __import__(module_name, fromlist=[handler_name])
    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    business_writes: list[str] = []
    task_writes: list[str] = []

    def fake_workflow(**kwargs):  # noqa: ANN003,ANN202
        checkpoint = kwargs["checkpoint"]
        checkpoint("fake.before_first_write")
        business_writes.append("first")
        _expire(clock)
        checkpoint("fake.before_second_write")
        business_writes.append("second")
        return {"ok": True}

    monkeypatch.setattr(module, "run_event_driven_news_workflow", fake_workflow)
    monkeypatch.setattr(module, "update_task_progress", lambda *_args, **_kwargs: task_writes.append("heartbeat"))
    monkeypatch.setattr(module, "is_task_cancellation_requested", lambda _task_id: False)

    with _deadline_context(clock), pytest.raises(TaskDeadlineExceeded):
        getattr(module, handler_name)(91, {})

    assert business_writes == ["first"]
    assert task_writes == ["heartbeat"]


def test_event_validation_deadline_prevents_impact_and_unit_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services.data_sync import unit_runner
    from src.services.market import market_validator_service as validator

    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    impact_writes: list[int] = []
    unit_writes: list[str] = []
    impact = {
        "id": 7,
        "event_id": "event-7",
        "ts_code": "600000.SH",
        "event_time": "2026-07-15T10:00:00",
        "final_confidence": 0.5,
    }
    unit = {"id": 70, "entity_id": "7", "metadata": {"impact": impact}}
    claims = iter([[unit], []])
    monkeypatch.setattr(validator, "_load_candidate_impacts", lambda **_kwargs: [impact])
    monkeypatch.setattr(validator, "prepare_sync_units", lambda **_kwargs: {"planned": 1})
    monkeypatch.setattr(validator, "reclaim_stale_units", lambda **_kwargs: 0)
    monkeypatch.setattr(validator, "unit_status_counts", lambda _key: {"PENDING": 1})
    monkeypatch.setattr(unit_runner, "claim_sync_units", lambda **_kwargs: next(claims))
    monkeypatch.setattr(
        validator,
        "validate_one_impact",
        lambda _row: {"status": "validated", "verdict": "confirmed", "horizons": {}},
    )
    monkeypatch.setattr(
        validator,
        "_write_market_validation",
        lambda impact_id, *_args: impact_writes.append(impact_id),
    )
    monkeypatch.setattr(validator, "mark_unit_ok", lambda *_args, **_kwargs: unit_writes.append("ok"))
    monkeypatch.setattr(validator, "mark_unit_skipped", lambda *_args, **_kwargs: unit_writes.append("skipped"))
    monkeypatch.setattr(validator, "mark_unit_failed", lambda *_args, **_kwargs: unit_writes.append("failed"))

    def checkpoint(stage: str) -> None:
        if stage == "event_validation.before_impact_write":
            _expire(clock)
        task_checkpoint(stage)

    with _deadline_context(clock), pytest.raises(TaskDeadlineExceeded):
        validator.validate_event_impacts(checkpoint=checkpoint)

    assert impact_writes == []
    assert unit_writes == []


def test_postmarket_pipeline_checks_after_each_step_before_next_write(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services.task_handler_parts import snapshots

    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    business_writes: list[str] = []

    def handler(_task_id: int, _payload: dict) -> dict:
        business_writes.append("validation")
        _expire(clock)
        return {"ok": True}

    monkeypatch.setattr(snapshots, "get_task_handler", lambda _name: handler)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)

    with _deadline_context(clock), pytest.raises(TaskDeadlineExceeded):
        snapshots._postmarket_event_pipeline_task(91, {})

    assert business_writes == ["validation"]


def test_research_pipeline_has_before_after_checkpoints_for_all_six_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.services.task_handler_parts import snapshots

    stages: list[str] = []
    executed: list[str] = []

    def handler_for(step_name: str):  # noqa: ANN202
        return lambda _task_id, _payload: executed.append(step_name) or {"ok": True}

    monkeypatch.setattr(snapshots, "task_checkpoint", stages.append)
    monkeypatch.setattr(snapshots, "get_task_handler", lambda name: handler_for(name))
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)

    result = snapshots._postmarket_research_snapshot_pipeline_task(91, {})

    assert result["step_count"] == 6
    assert len(executed) == 6
    assert stages == [
        stage
        for step_name in executed
        for stage in (f"pipeline.{step_name}.before", f"pipeline.{step_name}.after")
    ]


def test_research_pipeline_deadline_prevents_later_step_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.services.task_handler_parts import snapshots

    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    business_writes: list[str] = []

    def first_step(_task_id: int, _payload: dict) -> dict:
        business_writes.append("factor_snapshot")
        _expire(clock)
        return {"ok": True}

    monkeypatch.setattr(snapshots, "get_task_handler", lambda _name: first_step)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)

    with _deadline_context(clock), pytest.raises(TaskDeadlineExceeded):
        snapshots._postmarket_research_snapshot_pipeline_task(91, {})

    assert business_writes == ["factor_snapshot"]


def test_report_persist_checkpoint_blocks_report_business_write(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.workflows import event_driven_news_workflow as workflow

    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    writes: list[str] = []
    monkeypatch.setattr(workflow, "list_recent_event_impacts_for_report", lambda **_kwargs: [])
    monkeypatch.setattr(workflow, "assess_required_datasets", lambda *_args, **_kwargs: {"status": "OK", "grade": "A"})
    monkeypatch.setattr(workflow, "save_report", lambda **_kwargs: writes.append("report") or {"id": 1})

    def checkpoint(stage: str) -> None:
        if stage == "event_workflow.report.before_persist":
            _expire(clock)
        task_checkpoint(stage)

    with _deadline_context(clock), pytest.raises(TaskDeadlineExceeded):
        workflow._save_event_report(
            {"created": 1},
            family_id=None,
            user_id=None,
            account_id=None,
            checkpoint=checkpoint,
        )

    assert writes == []


def test_parallel_deadline_copies_context_cancels_pending_and_drains_running() -> None:
    from src.services.data_sync.unit_runner import run_parallel_pool

    clock = FakeClock(datetime(2026, 7, 16, 10, 0, 0, tzinfo=timezone.utc))
    first_started = Event()
    release_first = Event()
    first_drained = Event()
    started: list[int] = []
    writes: list[int] = []
    lock = Lock()

    def run_one(item: int) -> dict[str, int]:
        with lock:
            started.append(item)
        task_checkpoint(f"parallel.{item}.start")
        if item == 0:
            first_started.set()
            release_first.wait(timeout=2)
            try:
                task_checkpoint("parallel.0.before_write")
                writes.append(item)
            finally:
                first_drained.set()
            return {"item": item}
        first_started.wait(timeout=2)
        _expire(clock)
        release_first.set()
        task_checkpoint("parallel.1.before_write")
        writes.append(item)
        return {"item": item}

    with _deadline_context(clock), pytest.raises(TaskDeadlineExceeded):
        run_parallel_pool([0, 1, 2, 3], run_one, worker_count=2, capacity=2, progress_stage="deadline")

    assert first_drained.is_set(), "parent returned before the already-running future drained"
    assert sorted(started) == [0, 1]
    assert writes == []
