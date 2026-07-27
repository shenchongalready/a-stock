from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from src.infrastructure.task_execution_context import TaskCancellationRequested
from src.services.data_sync import task_run_creation_service as creation
from src.services.data_sync.task_concurrency_service import TaskFlight
from src.services.data_sync.task_outcome_service import (
    ChildOutcomeState,
    ChildTaskFailed,
    child_exception_outcome,
    classify_child_result,
)
from src.services.task_handler_parts import data_plans, snapshots


pytestmark = pytest.mark.unit


def _classify(result: Any):  # noqa: ANN202
    return classify_child_result(
        result,
        task_id=41,
        parent_task_type="parent.task",
        child_task_type="child.task",
    )


@pytest.mark.parametrize(
    "result,reason",
    [
        ({"ok": False}, "ok_false"),
        ({"success": False}, "success_false"),
        ({"failed": 1}, "failed_nonzero"),
        ({"failed": ["one"]}, "failed_nonzero"),
        ({"failed_count": 2}, "failed_count_nonzero"),
        ({"status": "FAILED"}, "status_failed"),
        ({"status": "error"}, "status_error"),
        ({"status": "partial"}, "status_partial"),
        ({"status": "unavailable"}, "status_unavailable"),
        (None, "invalid_result"),
    ],
)
def test_child_outcome_failure_matrix(result: Any, reason: str) -> None:
    outcome = _classify(result)
    assert outcome.state is ChildOutcomeState.FAILED
    assert outcome.reason == reason
    assert outcome.public_summary and "Reference: TASK-ERR-" in outcome.public_summary


@pytest.mark.parametrize(
    "result",
    [
        {"ok": True, "degraded": True, "source_quality": "stale_cache"},
        {"success": True, "failed": 0, "failed_count": 0},
        {"status": "degraded", "degraded": True},
    ],
)
def test_usable_degraded_and_zero_failure_counts_remain_success(result: dict[str, Any]) -> None:
    assert _classify(result).state is ChildOutcomeState.SUCCEEDED


def test_child_cancellation_is_not_failure() -> None:
    assert _classify({"cancelled": True, "failed_count": 3}).state is ChildOutcomeState.CANCELLED


def test_raw_child_exception_is_logged_but_public_summary_is_safe(caplog: pytest.LogCaptureFixture) -> None:
    secret = "SELECT secret FROM /Users/private/task"
    try:
        raise RuntimeError(secret)
    except RuntimeError as exc:
        outcome = child_exception_outcome(
            exc,
            task_id=9,
            parent_task_type="parent.task",
            child_task_type="child.task",
        )

    assert secret in caplog.text
    assert outcome.public_summary and secret not in outcome.public_summary
    assert outcome.public_summary.startswith("Task failed unexpectedly. Reference: TASK-ERR-")


@pytest.mark.parametrize(
    "failed_result",
    [
        {"ok": False},
        {"status": "partial"},
        {"failed_count": 1},
    ],
)
def test_pipeline_failure_stops_before_later_step(
    monkeypatch: pytest.MonkeyPatch,
    failed_result: dict[str, Any],
) -> None:
    calls: list[str] = []

    def handler(name: str):  # noqa: ANN202
        def run(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
            calls.append(name)
            return failed_result if name == "first.step" else {"ok": True}

        return run

    monkeypatch.setattr(snapshots, "get_task_handler", handler)
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda _stage: None)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)

    with pytest.raises(ChildTaskFailed):
        snapshots._run_pipeline_steps(
            5,
            [("first.step", {}), ("must.not.run", {})],
            parent_task_type="event.postmarket_pipeline",
        )
    assert calls == ["first.step"]


def test_pipeline_exception_is_safe_and_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "postgresql://secret@host/db"
    calls: list[str] = []

    def handler(name: str):  # noqa: ANN202
        def run(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
            calls.append(name)
            if name == "first.step":
                raise RuntimeError(secret)
            return {"ok": True}

        return run

    monkeypatch.setattr(snapshots, "get_task_handler", handler)
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda _stage: None)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)

    with pytest.raises(ChildTaskFailed) as raised:
        snapshots._run_pipeline_steps(5, [("first.step", {}), ("must.not.run", {})])
    assert calls == ["first.step"]
    assert secret not in str(raised.value)


def test_pipeline_cancellation_and_degraded_result_keep_existing_semantics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cancelled: list[dict[str, Any]] = []
    results = iter(
        [
            {"ok": True, "degraded": True},
            {"cancelled": True, "reason": "operator"},
        ]
    )
    monkeypatch.setattr(snapshots, "get_task_handler", lambda _name: lambda *_args: next(results))
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda _stage: None)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(
        snapshots,
        "mark_task_cancelled",
        lambda _task_id, *, result: cancelled.append(result),
    )

    result = snapshots._run_pipeline_steps(5, [("degraded.step", {}), ("cancel.step", {})])
    assert result["cancelled"] is True
    assert result["completed_steps"] == 1
    assert cancelled == [result]


@pytest.mark.parametrize("module", [snapshots, data_plans])
def test_cooperative_cancellation_exception_is_never_downgraded_to_child_failure(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
) -> None:
    cancellation = TaskCancellationRequested(task_id=5, stage="child.write")

    def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
        raise cancellation

    if module is snapshots:
        monkeypatch.setattr(snapshots, "get_task_handler", lambda _name: handler)
        monkeypatch.setattr(snapshots, "task_checkpoint", lambda _stage: None)
        monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)
        invoke = lambda: snapshots._run_pipeline_steps(5, [("child.step", {})])
    else:
        invoke = lambda: data_plans._run_plan_child(
            task_id=5,
            parent_task_type="data.catchup_once",
            child_task_type="child.step",
            handler=handler,
            payload={},
        )

    with pytest.raises(TaskCancellationRequested) as raised:
        invoke()
    assert raised.value is cancellation


def _plan(*actions: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ready",
        "target_trade_date": "2026-07-20",
        "actions": [
            {
                "sequence": idx,
                "action_id": action["task_type"],
                "readiness": "ready_to_queue",
                "payload": {},
                **action,
            }
            for idx, action in enumerate(actions, start=1)
        ],
    }


def _patch_plan_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data_plans, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(data_plans, "is_task_cancellation_requested", lambda _task_id: False)


def test_backfill_continues_all_independent_actions_then_parent_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_plan_runtime(monkeypatch)
    monkeypatch.setattr(
        data_plans,
        "build_data_backfill_plan",
        lambda **_kwargs: _plan(
            {"task_type": "child.fail"},
            {"task_type": "child.ok"},
            {"task_type": "child.partial"},
        ),
    )
    called: list[str] = []

    def get_handler(task_type: str):  # noqa: ANN202
        def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
            called.append(task_type)
            if task_type == "child.fail":
                return {"ok": False}
            if task_type == "child.partial":
                return {"status": "partial"}
            return {"ok": True}

        return handler

    monkeypatch.setattr(data_plans, "get_task_handler", get_handler)

    with pytest.raises(ChildTaskFailed) as raised:
        data_plans._data_historical_backfill_once_task(7, {})
    assert called == ["child.fail", "child.ok", "child.partial"]
    assert raised.value.failed_count == 2


def test_catchup_followup_failure_makes_parent_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.services.data_sync import data_catchup_plan_service

    _patch_plan_runtime(monkeypatch)
    monkeypatch.setattr(
        data_plans,
        "build_data_catchup_plan",
        lambda **_kwargs: _plan(
            {"task_type": "market.incremental_sync", "action_id": "market_incremental_catchup"}
        ),
    )
    called: list[str] = []

    def get_handler(task_type: str):  # noqa: ANN202
        def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
            called.append(task_type)
            if len(called) == 2:
                return {"failed_count": 1}
            return {"ok": True}

        return handler

    monkeypatch.setattr(data_plans, "get_task_handler", get_handler)
    monkeypatch.setattr(
        data_catchup_plan_service,
        "latest_dataset_dates",
        lambda datasets: {
            dataset: (datetime(2026, 7, 20).date() if dataset != "adj_factors" else datetime(2026, 7, 19).date())
            for dataset in datasets
        },
    )

    with pytest.raises(ChildTaskFailed):
        data_plans._data_catchup_once_task(8, {})
    assert called == ["market.incremental_sync", "market.incremental_sync"]


def _dispatch_failed_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": 501,
        "task_type": "report.stock_analysis",
        "queue_name": "llm",
        "status": "failed",
        "idempotency_key": "same-key",
        "concurrency_key": "report.stock_analysis:7:600000.SH",
        "payload": {"ts_code": "600000.SH", "window_days": 30},
        "created_by_user_id": 7,
        "account_id": 9,
        "error_code": "DISPATCH_FAILED",
        "error_summary": "Task dispatch failed. Please retry later.",
        "result": {"stale": True},
        "progress_current": 2,
        "progress_total": 4,
        "cancellation_requested": True,
        "run_generation": 0,
        "started_at": None,
        "finished_at": datetime(2026, 7, 20, tzinfo=timezone.utc),
        "execution_token": None,
        "worker_id": None,
        "lease_expires_at": None,
        "retry_count": 0,
        "max_retries": 2,
    }
    row.update(overrides)
    return row


def _create_same_task() -> creation.TaskRunRecord:
    return creation.create_task_run(
        task_type="report.stock_analysis",
        payload={"ts_code": "600000.SH", "window_days": 30},
        idempotency_key="same-key",
        created_by_user_id=7,
        account_id=9,
        max_retries=2,
    )


def _trade_journal_row(
    *,
    status: str = "queued",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": 801,
        "task_type": "trade_journal.analyze",
        "queue_name": "interactive",
        "status": status,
        "idempotency_key": "journal-key",
        "concurrency_key": None,
        "payload": payload or {"file_path": "journal.csv", "persist_reviews": False},
        "created_by_user_id": 7,
        "account_id": None,
    }


def _create_trade_journal_task(
    *,
    task_type: str = "trade_journal.analyze",
    payload: dict[str, Any] | None = None,
    created_by_user_id: int = 7,
    account_id: int | None = None,
) -> creation.TaskRunRecord:
    return creation.create_task_run(
        task_type=task_type,
        payload=payload or {"file_path": "journal.csv", "persist_reviews": False},
        idempotency_key="journal-key",
        created_by_user_id=created_by_user_id,
        account_id=account_id,
    )


@pytest.mark.parametrize("status", ["queued", "running"])
def test_active_idempotency_without_concurrency_key_reuses_same_canonical(
    monkeypatch: pytest.MonkeyPatch,
    status: str,
) -> None:
    existing = _trade_journal_row(status=status)
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(existing))
    monkeypatch.setattr(
        creation,
        "get_active_task_run_by_concurrency_key",
        lambda _key: (_ for _ in ()).throw(AssertionError("no concurrency key lookup expected")),
    )
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("INSERT must not run")),
    )

    reused = _create_trade_journal_task()

    assert reused["id"] == 801
    assert reused.created is False
    assert creation.task_run_should_dispatch(reused) is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"task_type": "shadow_account.analyze"},
        {"payload": {"file_path": "other.csv", "persist_reviews": False}},
        {"created_by_user_id": 8},
        {"account_id": 9},
    ],
)
def test_active_idempotency_without_concurrency_key_rejects_canonical_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, Any],
) -> None:
    existing = _trade_journal_row(status="running")
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(existing))
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("INSERT must not run")),
    )

    with pytest.raises(creation.TaskConcurrencyConflict) as raised:
        _create_trade_journal_task(**overrides)

    assert raised.value.existing_task_id == 801


def test_uncontended_idempotent_insert_does_not_add_winner_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads = 0
    winner = _trade_journal_row()

    def read(_key: str) -> None:
        nonlocal reads
        reads += 1
        return None

    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", read)
    monkeypatch.setattr(creation, "fetch_one_returning", lambda *_args, **_kwargs: dict(winner))

    created = _create_trade_journal_task()

    assert created.created is True
    assert created["id"] == 801
    assert reads == 1


@pytest.mark.parametrize("same_canonical", [True, False])
def test_idempotency_unique_race_reloads_exact_winner_before_concurrency(
    monkeypatch: pytest.MonkeyPatch,
    same_canonical: bool,
) -> None:
    winner = _trade_journal_row(
        payload={
            "file_path": "journal.csv" if same_canonical else "other.csv",
            "persist_reviews": False,
        }
    )
    reads = 0
    race_error = IntegrityError("INSERT INTO task_runs", {}, RuntimeError("idempotency unique violation"))

    def read(_key: str) -> dict[str, Any] | None:
        nonlocal reads
        reads += 1
        return None if reads == 1 else dict(winner)

    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", read)
    monkeypatch.setattr(
        creation,
        "get_active_task_run_by_concurrency_key",
        lambda _key: (_ for _ in ()).throw(AssertionError("exact winner must be resolved first")),
    )
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(race_error),
    )

    if same_canonical:
        reused = _create_trade_journal_task()
        assert reused["id"] == 801
        assert reused.created is False
        assert creation.task_run_should_dispatch(reused) is False
    else:
        with pytest.raises(creation.TaskConcurrencyConflict) as raised:
            _create_trade_journal_task()
        assert raised.value.existing_task_id == 801
    assert reads == 2


def test_idempotency_unique_race_without_winner_reraises_original_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    race_error = IntegrityError("INSERT INTO task_runs", {}, RuntimeError("other constraint"))
    reads = 0

    def read(_key: str) -> None:
        nonlocal reads
        reads += 1
        return None

    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", read)
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(race_error),
    )

    with pytest.raises(IntegrityError) as raised:
        _create_trade_journal_task()

    assert raised.value is race_error
    assert reads == 2


def test_idempotency_winner_releases_acquired_flight_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = _active_slot_row(same_canonical=True)
    winner = {**existing, "idempotency_key": "same-key"}
    reads = iter([None, dict(winner)])
    active_reads = 0
    releases: list[TaskFlight] = []
    flight = TaskFlight(True, "owner", "lock", str(existing["concurrency_key"]))

    def read_active(_key: str) -> None:
        nonlocal active_reads
        active_reads += 1
        return None

    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: next(reads))
    monkeypatch.setattr(creation, "get_active_task_run_by_concurrency_key", read_active)
    monkeypatch.setattr(creation, "acquire_task_flight", lambda *_args, **_kwargs: flight)
    monkeypatch.setattr(creation, "release_task_flight", releases.append)
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            IntegrityError("INSERT INTO task_runs", {}, RuntimeError("idempotency unique violation"))
        ),
    )

    reused = _create_same_task()

    assert reused["id"] == 777
    assert reused.created is False
    assert active_reads == 1
    assert releases == [flight]


def test_six_idempotency_insert_racers_share_one_task_and_one_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    racers = 6
    first_reads = threading.Barrier(racers)
    local = threading.local()
    lock = threading.Lock()
    winner: dict[str, Any] | None = None
    insert_count = 0
    exact_reads = 0
    broker_dispatches: list[int] = []

    def read(_key: str) -> dict[str, Any] | None:
        nonlocal exact_reads
        count = getattr(local, "reads", 0)
        local.reads = count + 1
        with lock:
            exact_reads += 1
        if count == 0:
            first_reads.wait(timeout=5)
            return None
        with lock:
            return dict(winner) if winner is not None else None

    def insert(_sql: str, _params: dict[str, Any]) -> dict[str, Any]:
        nonlocal winner, insert_count
        with lock:
            if winner is None:
                winner = _trade_journal_row()
                insert_count += 1
                return dict(winner)
        raise IntegrityError("INSERT INTO task_runs", {}, RuntimeError("idempotency unique violation"))

    def create_and_dispatch(_index: int) -> creation.TaskRunRecord:
        task = _create_trade_journal_task()
        if creation.task_run_should_dispatch(task):
            with lock:
                broker_dispatches.append(int(task["id"]))
        return task

    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", read)
    monkeypatch.setattr(creation, "fetch_one_returning", insert)

    with ThreadPoolExecutor(max_workers=racers) as pool:
        results = list(pool.map(create_and_dispatch, range(racers)))

    assert {result["id"] for result in results} == {801}
    assert sum(result.created for result in results) == 1
    assert insert_count == 1
    assert exact_reads == racers + (racers - 1)
    assert broker_dispatches == [801]


def test_dispatch_failed_same_canonical_resets_same_id_with_single_cas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = _dispatch_failed_row()
    captured: dict[str, Any] = {}
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(existing))
    monkeypatch.setattr(creation, "get_active_task_run_by_concurrency_key", lambda _key: None)

    def recover(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(sql=sql, params=params)
        return {
            **existing,
            "status": "queued",
            "error_code": None,
            "error_summary": None,
            "result": None,
            "progress_current": 0,
            "progress_total": None,
            "cancellation_requested": False,
            "finished_at": None,
        }

    monkeypatch.setattr(creation, "fetch_one_returning", recover)
    recovered = _create_same_task()

    assert recovered["id"] == existing["id"]
    assert recovered.created is True
    assert recovered.reuse_reason is None
    assert creation.task_run_should_dispatch(recovered) is True
    assert "status = 'failed'" in captured["sql"]
    assert "error_code = 'DISPATCH_FAILED'" in captured["sql"]
    assert "run_generation = 0" in captured["sql"]
    assert "payload = CAST(:expected_payload AS jsonb)" in captured["sql"]
    assert captured["params"]["task_id"] == 501
    assert captured["params"]["expected_payload"] == '{"ts_code": "600000.SH", "window_days": 30}'
    assert recovered["retry_count"] == existing["retry_count"]
    assert recovered["max_retries"] == existing["max_retries"]


def test_same_task_can_recover_again_after_second_never_dispatched_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _dispatch_failed_row()
    cas_count = 0
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(state))
    monkeypatch.setattr(creation, "get_active_task_run_by_concurrency_key", lambda _key: None)

    def recover(_sql: str, _params: dict[str, Any]) -> dict[str, Any] | None:
        nonlocal cas_count
        if state["status"] != "failed":
            return None
        cas_count += 1
        state.update(status="queued", error_code=None, finished_at=None)
        return dict(state)

    monkeypatch.setattr(creation, "fetch_one_returning", recover)
    first = _create_same_task()
    state.update(status="failed", error_code="DISPATCH_FAILED", finished_at=datetime.now(timezone.utc))
    second = _create_same_task()

    assert first["id"] == second["id"] == 501
    assert first.created is second.created is True
    assert cas_count == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "succeeded", "error_code": None},
        {"status": "cancelled", "error_code": None},
        {"error_code": "ValueError"},
        {"run_generation": 1},
        {"started_at": datetime(2026, 7, 20, tzinfo=timezone.utc)},
        {"execution_token": "old-token"},
        {"worker_id": "worker-old"},
        {"lease_expires_at": datetime(2026, 7, 20, tzinfo=timezone.utc)},
    ],
)
def test_terminal_or_executed_tasks_are_never_recovered(
    monkeypatch: pytest.MonkeyPatch,
    overrides: dict[str, Any],
) -> None:
    existing = _dispatch_failed_row(**overrides)
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(existing))
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("CAS must not run")),
    )

    reused = _create_same_task()
    assert reused.created is False
    assert reused["id"] == 501
    assert creation.task_run_should_dispatch(reused) is False


@pytest.mark.parametrize(
    "task_type,payload,user_id,account_id",
    [
        ("report.event_driven", {"ts_code": "600000.SH", "window_days": 30}, 7, 9),
        ("report.stock_analysis", {"ts_code": "000001.SZ", "window_days": 30}, 7, 9),
        ("report.stock_analysis", {"ts_code": "600000.SH", "window_days": 30}, 8, 9),
        ("report.stock_analysis", {"ts_code": "600000.SH", "window_days": 30}, 7, 10),
    ],
)
def test_different_canonical_owner_or_account_cannot_recover(
    monkeypatch: pytest.MonkeyPatch,
    task_type: str,
    payload: dict[str, Any],
    user_id: int,
    account_id: int,
) -> None:
    existing = _dispatch_failed_row()
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(existing))
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("CAS must not run")),
    )
    reused = creation.create_task_run(
        task_type=task_type,
        payload=payload,
        idempotency_key="same-key",
        created_by_user_id=user_id,
        account_id=account_id,
    )
    assert reused.created is False
    assert creation.task_run_should_dispatch(reused) is False


def test_two_concurrent_recoverers_dispatch_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    state = _dispatch_failed_row()
    state_lock = threading.Lock()
    first_reads = threading.Barrier(2)
    local = threading.local()

    def read(_key: str) -> dict[str, Any]:
        with state_lock:
            snapshot = dict(state)
        count = getattr(local, "reads", 0)
        local.reads = count + 1
        if count == 0:
            first_reads.wait(timeout=5)
        return snapshot

    def recover(_sql: str, _params: dict[str, Any]) -> dict[str, Any] | None:
        with state_lock:
            if state["status"] != "failed" or state["error_code"] != "DISPATCH_FAILED":
                return None
            state.update(
                status="queued",
                error_code=None,
                error_summary=None,
                result=None,
                progress_current=0,
                progress_total=None,
                cancellation_requested=False,
                finished_at=None,
            )
            return dict(state)

    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", read)
    monkeypatch.setattr(
        creation,
        "get_active_task_run_by_concurrency_key",
        lambda _key: dict(state) if state["status"] in {"queued", "running"} else None,
    )
    monkeypatch.setattr(creation, "fetch_one_returning", recover)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: _create_same_task(), range(2)))

    assert {result["id"] for result in results} == {501}
    assert sum(result.created for result in results) == 1
    assert sum(creation.task_run_should_dispatch(result) for result in results) == 1
    loser = next(result for result in results if not result.created)
    assert loser.reuse_reason == "single_flight_active"


def _active_slot_row(*, same_canonical: bool) -> dict[str, Any]:
    return {
        "id": 777,
        "task_type": "report.stock_analysis",
        "status": "running",
        "idempotency_key": "other-key",
        "concurrency_key": "report.stock_analysis:7:600000.SH",
        "payload": {
            "ts_code": "600000.SH",
            "window_days": 30 if same_canonical else 60,
        },
        "created_by_user_id": 7,
        "account_id": 9,
    }


def test_preexisting_same_canonical_active_slot_reuses_without_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed = _dispatch_failed_row()
    active = _active_slot_row(same_canonical=True)
    cas_calls = 0
    active_keys: list[str | None] = []
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(failed))
    monkeypatch.setattr(
        creation,
        "get_active_task_run_by_concurrency_key",
        lambda key: active_keys.append(key) or dict(active),
    )

    def forbidden_cas(*_args: Any, **_kwargs: Any) -> None:
        nonlocal cas_calls
        cas_calls += 1
        raise AssertionError("occupied slot must not reset the failed row")

    monkeypatch.setattr(creation, "fetch_one_returning", forbidden_cas)
    reused = _create_same_task()

    assert reused["id"] == 777
    assert reused.created is False
    assert reused.reuse_reason == "single_flight_active"
    assert creation.task_run_should_dispatch(reused) is False
    assert cas_calls == 0
    assert active_keys == [failed["concurrency_key"]]
    assert failed == _dispatch_failed_row()


def test_preexisting_different_canonical_active_slot_conflicts_without_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed = _dispatch_failed_row()
    active = _active_slot_row(same_canonical=False)
    cas_calls = 0
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(failed))
    monkeypatch.setattr(creation, "get_active_task_run_by_concurrency_key", lambda _key: dict(active))

    def forbidden_cas(*_args: Any, **_kwargs: Any) -> None:
        nonlocal cas_calls
        cas_calls += 1
        raise AssertionError("occupied slot must not reset the failed row")

    monkeypatch.setattr(creation, "fetch_one_returning", forbidden_cas)
    with pytest.raises(creation.TaskConcurrencyConflict) as raised:
        _create_same_task()

    assert raised.value.existing_task_id == 777
    assert cas_calls == 0
    assert failed == _dispatch_failed_row()


@pytest.mark.parametrize("same_canonical", [True, False])
def test_partial_unique_race_reloads_active_slot_and_reuses_or_conflicts(
    monkeypatch: pytest.MonkeyPatch,
    same_canonical: bool,
) -> None:
    failed = _dispatch_failed_row()
    active = _active_slot_row(same_canonical=same_canonical)
    active_reads = iter([None, dict(active)])
    race_error = IntegrityError("UPDATE task_runs", {}, RuntimeError("partial unique violation"))
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(failed))
    monkeypatch.setattr(creation, "get_active_task_run_by_concurrency_key", lambda _key: next(active_reads))
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(race_error),
    )

    if same_canonical:
        reused = _create_same_task()
        assert reused["id"] == 777
        assert reused.created is False
        assert reused.reuse_reason == "single_flight_active"
        assert creation.task_run_should_dispatch(reused) is False
    else:
        with pytest.raises(creation.TaskConcurrencyConflict) as raised:
            _create_same_task()
        assert raised.value.existing_task_id == 777
    assert failed == _dispatch_failed_row()


def test_partial_unique_race_without_active_slot_reraises_original_integrity_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed = _dispatch_failed_row()
    race_error = IntegrityError("UPDATE task_runs", {}, RuntimeError("unknown integrity failure"))
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda _key: dict(failed))
    monkeypatch.setattr(creation, "get_active_task_run_by_concurrency_key", lambda _key: None)
    monkeypatch.setattr(
        creation,
        "fetch_one_returning",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(race_error),
    )

    with pytest.raises(IntegrityError) as raised:
        _create_same_task()
    assert raised.value is race_error
    assert failed == _dispatch_failed_row()


def test_recovered_record_dispatches_through_scheduler_and_user_enqueue_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.api import market_routes
    from src.schedulers import jobs

    dispatched: list[tuple[str, int]] = []

    def recovered() -> creation.TaskRunRecord:
        return creation.TaskRunRecord(
            {"id": 501, "status": "queued", "task_type": "market.incremental_sync"},
            created=True,
        )

    monkeypatch.setattr(jobs, "create_task_run", lambda **_kwargs: recovered())
    monkeypatch.setattr(
        jobs,
        "enqueue_task_run",
        lambda task_id: dispatched.append(("scheduler", task_id)) or {"message_id": "scheduler"},
    )
    scheduler_result = jobs._enqueue_scheduler_task(
        task_type="market.incremental_sync",
        payload={"datasets": ["daily"]},
        idempotency_key="same-key",
    )

    monkeypatch.setattr(market_routes, "create_task_run", lambda **_kwargs: recovered())
    monkeypatch.setattr(market_routes, "get_task_run", lambda _task_id: None)
    monkeypatch.setattr(
        market_routes,
        "enqueue_task_run",
        lambda task_id: dispatched.append(("user", task_id)) or {"message_id": "user"},
    )
    market_routes._enqueue_market_task(
        task_type="market.incremental_sync",
        payload={"datasets": ["daily"]},
        idempotency_key="same-key",
        queued_message="queued",
        existing_message="exists",
        created_by_user_id=7,
    )

    assert scheduler_result["queued"] is True
    assert dispatched == [("scheduler", 501), ("user", 501)]
