from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from threading import Lock, Thread
from typing import Any

import pytest

from src.infrastructure.task_execution_context import (
    TaskLeaseLost,
    current_task_execution_token,
    managed_task_claim,
    task_checkpoint,
    task_deadline_context,
    task_execution_lease_context,
    task_lease_renewal,
)
from src.schedulers import jobs as scheduler_jobs
from src.services.data_sync import task_run_service


pytestmark = pytest.mark.unit
_SUPERVISOR_WAIT_HEADROOM_SECONDS = 12


def _checksum(state: dict[str, Any]) -> str:
    return hashlib.sha256(repr(sorted(state.items())).encode()).hexdigest()


def _wait_until(predicate: Any, *, timeout: float = 1.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_double_delivery_claims_exactly_one_execution_token(monkeypatch: pytest.MonkeyPatch) -> None:
    state: dict[str, Any] = {"status": "queued", "run_generation": 0}
    lock = Lock()

    def fake_returning(sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        assert "WHERE id = :task_id AND status = 'queued'" in sql
        assert "run_generation = run_generation + 1" in sql
        with lock:
            if state["status"] != "queued":
                return None
            state.update(
                status="running",
                execution_token=params["execution_token"],
                worker_id=params["worker_id"],
                run_generation=int(state["run_generation"]) + 1,
            )
            return dict(state)

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_returning)
    claims: list[dict[str, Any] | None] = []
    threads = [Thread(target=lambda: claims.append(task_run_service.mark_task_running(7))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    won = [row for row in claims if row is not None]
    assert len(won) == 1
    assert len(str(won[0]["execution_token"])) == 64
    assert state["run_generation"] == 1


@pytest.mark.parametrize(
    ("writer_name", "kwargs"),
    [
        ("renew_task_lease", {"lease_seconds": 90}),
        ("update_task_progress", {"stage": "half", "progress_current": 1}),
        ("mark_task_retry_queued", {"error_code": "E", "error_summary": "failed"}),
        ("mark_task_cancelled", {"result": {"cancelled": True}}),
        ("mark_task_succeeded", {"result": {"ok": True}}),
        ("mark_task_failed", {"error_code": "E", "error_summary": "failed"}),
    ],
)
def test_old_token_all_state_writes_are_zero_rows_and_do_not_release_flight(
    monkeypatch: pytest.MonkeyPatch,
    writer_name: str,
    kwargs: dict[str, Any],
) -> None:
    state = {
        "id": 11,
        "status": "running",
        "execution_token": "new-token",
        "run_generation": 2,
        "progress_current": 3,
        "result": None,
        "payload": {"_task_flight": {"key": "flight"}},
    }
    before = _checksum(state)
    captured: dict[str, Any] = {}
    releases: list[dict[str, Any] | None] = []

    def fake_returning(sql: str, params: dict[str, Any]) -> None:
        captured.update(sql=sql, params=params)
        assert params["execution_token"] == "old-token"
        return None

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_returning)
    monkeypatch.setattr(task_run_service, "release_task_flight_from_payload", releases.append)
    writer = getattr(task_run_service, writer_name)
    result = writer(11, execution_token="old-token", **kwargs)

    assert result is None
    assert "status = 'running'" in captured["sql"]
    assert "execution_token = :execution_token" in captured["sql"]
    assert _checksum(state) == before
    assert releases == []


@pytest.mark.parametrize(
    ("writer_name", "kwargs"),
    [
        ("renew_task_lease", {"lease_seconds": 90}),
        ("update_task_progress", {"stage": "half", "progress_current": 1}),
        ("mark_task_retry_queued", {"error_code": "E", "error_summary": "failed"}),
        ("mark_task_cancelled", {"result": {"cancelled": True}}),
        ("mark_task_succeeded", {"result": {"ok": True}}),
        ("mark_task_failed", {"error_code": "E", "error_summary": "failed"}),
    ],
)
def test_local_lease_loss_blocks_all_ownership_writes_before_database_even_with_explicit_token(
    monkeypatch: pytest.MonkeyPatch,
    writer_name: str,
    kwargs: dict[str, Any],
) -> None:
    database_calls: list[tuple[str, dict[str, Any]]] = []
    releases: list[dict[str, Any] | None] = []
    clears: list[int] = []
    monkeypatch.setattr(
        task_run_service,
        "fetch_one_returning",
        lambda sql, params: database_calls.append((sql, params)) or {"id": 12},
    )
    monkeypatch.setattr(task_run_service, "release_task_flight_from_payload", releases.append)
    monkeypatch.setattr(task_run_service, "clear_task_execution_lease", clears.append)

    with task_execution_lease_context(task_id=12, execution_token="context-token"), task_lease_renewal(
        task_id=12,
        interval_seconds=0.01,
        lease_seconds=0.1,
        renew=lambda: False,
    ) as handle:
        assert _wait_until(handle.lost.is_set)
        writer = getattr(task_run_service, writer_name)
        result = writer(12, execution_token="explicit-token", **kwargs)

        assert result is None
        assert database_calls == []
        assert releases == []
        assert clears == []
        assert current_task_execution_token(12) == "context-token"


def test_queued_writes_without_lease_context_remain_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    database_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_returning(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        database_calls.append((sql, params))
        return {"id": 13, "status": "queued", "payload": {}}

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_returning)
    monkeypatch.setattr(task_run_service, "release_task_flight_from_payload", lambda _payload: None)

    assert task_run_service.mark_task_cancelled(13, result={"reason": "queued cancel"}) is not None
    assert (
        task_run_service.mark_task_failed(
            13,
            error_code="TASK_QUEUE_DISPATCH_FAILED",
            error_summary="dispatch failed",
            queued_only=True,
        )
        is not None
    )
    assert task_run_service.request_task_cancellation(13) is not None

    assert len(database_calls) == 3
    assert "status = 'queued' AND execution_token IS NULL" in database_calls[0][0]
    assert "status = 'queued' AND execution_token IS NULL" in database_calls[1][0]
    assert "status IN ('queued', 'running')" in database_calls[2][0]


def test_new_generation_can_take_over_and_finish(monkeypatch: pytest.MonkeyPatch) -> None:
    state: dict[str, Any] = {
        "id": 19,
        "status": "queued",
        "execution_token": None,
        "run_generation": 1,
        "payload": {},
    }

    def fake_returning(sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        if "run_generation = run_generation + 1" in sql:
            if state["status"] != "queued":
                return None
            state.update(
                status="running",
                execution_token=params["execution_token"],
                run_generation=int(state["run_generation"]) + 1,
            )
            return dict(state)
        if "current_stage = 'done'" in sql:
            if state["status"] != "running" or state["execution_token"] != params["execution_token"]:
                return None
            state.update(status="succeeded", result=params["result"])
            return dict(state)
        raise AssertionError(sql)

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_returning)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda _row: None)

    running = task_run_service.mark_task_running(19, execution_token="generation-2")
    assert running and running["run_generation"] == 2
    assert task_run_service.mark_task_succeeded(19, execution_token="generation-1", result={"old": True}) is None
    finished = task_run_service.mark_task_succeeded(19, execution_token="generation-2", result={"ok": True})
    assert finished and finished["status"] == "succeeded"
    assert state["run_generation"] == 2


def test_inline_self_managed_task_keeps_fenced_progress_and_terminal_compatibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sql_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_returning(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        sql_calls.append((sql, params))
        return {
            "id": params["task_id"],
            "status": params.get("status", "running"),
            "execution_token": params.get("execution_token"),
            "payload": {},
        }

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_returning)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda _row: None)

    running = task_run_service.mark_task_running(20, execution_token="inline-token", lease_seconds=90)
    assert running and current_task_execution_token(20) == "inline-token"
    assert sql_calls[0][1]["managed_claim"] is False
    assert task_run_service.update_task_progress(20, stage="inline progress") is not None
    assert task_run_service.mark_task_succeeded(20, result={"ok": True}) is not None
    assert current_task_execution_token(20) is None
    assert all(call[1].get("execution_token") == "inline-token" for call in sql_calls)

    with managed_task_claim():
        task_run_service.mark_task_running(21, execution_token="runner-token")
    assert sql_calls[-1][1]["managed_claim"] is True
    assert current_task_execution_token(21) is None


def test_queued_cancel_and_dispatch_failure_keep_compatibility(monkeypatch: pytest.MonkeyPatch) -> None:
    sql_calls: list[str] = []

    def fake_returning(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        sql_calls.append(sql)
        return {"id": params["task_id"], "status": params.get("status", "queued"), "payload": {}}

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_returning)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda _row: None)

    cancelled = task_run_service.mark_task_cancelled(21, result={"reason": "cancelled before start"})
    dispatch_failed = task_run_service.mark_task_failed(
        22,
        error_code="DISPATCH_FAILED",
        error_summary="broker unavailable",
    )
    assert cancelled and dispatch_failed
    assert all("status = 'queued' AND execution_token IS NULL" in sql for sql in sql_calls)


def test_live_lease_is_not_reclaimed_across_two_reaper_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_fetch(sql: str, _params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append(sql)
        return []

    monkeypatch.setattr(task_run_service, "fetch_all", fake_fetch)
    first = task_run_service.reclaim_expired_task_runs(limit=10)
    second = task_run_service.reclaim_expired_task_runs(limit=10)

    assert first == second == {"requeued": [], "failed": []}
    assert len(calls) == 2
    assert all("lease_expires_at < now()" in sql for sql in calls)
    assert all("FOR UPDATE SKIP LOCKED" in sql for sql in calls)


def test_expired_requeue_and_budget_exhaustion_are_single_claimed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    released: list[int] = []
    captured: dict[str, Any] = {}

    def fake_fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update(sql=sql, params=params)
        return [
            {"id": 31, "status": "queued", "retry_count": 1, "execution_token": None, "payload": {}},
            {"id": 32, "status": "failed", "retry_count": 2, "execution_token": "spent", "payload": {}},
        ]

    monkeypatch.setattr(task_run_service, "fetch_all", fake_fetch)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda row: released.append(int(row["id"])))

    result = task_run_service.reclaim_expired_task_runs(limit=2)
    assert [row["id"] for row in result["requeued"]] == [31]
    assert [row["id"] for row in result["failed"]] == [32]
    assert released == [32]
    assert "FOR UPDATE SKIP LOCKED" in captured["sql"]
    assert "execution_token = NULL" in captured["sql"]
    assert "worker_id = NULL" in captured["sql"]
    assert "retry_count < t.max_retries" in captured["sql"]


def test_two_sweepers_observe_one_expired_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = Lock()
    remaining = [{"id": 33, "status": "queued", "payload": {}}]
    results: list[dict[str, Any]] = []

    def fake_fetch(sql: str, _params: dict[str, Any]) -> list[dict[str, Any]]:
        assert "FOR UPDATE SKIP LOCKED" in sql
        with gate:
            return [remaining.pop()] if remaining else []

    monkeypatch.setattr(task_run_service, "fetch_all", fake_fetch)
    threads = [Thread(target=lambda: results.append(task_run_service.reclaim_expired_task_runs(limit=1))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    claimed_ids = [row["id"] for result in results for row in result["requeued"]]
    assert claimed_ids == [33]


def test_reaper_processes_expired_before_queued_and_dispatches_each_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    dispatched: list[int] = []
    monkeypatch.setattr(
        scheduler_jobs,
        "reclaim_expired_task_runs",
        lambda **_kwargs: order.append("expired") or {"requeued": [{"id": 41}], "failed": [{"id": 42}]},
    )
    monkeypatch.setattr(
        scheduler_jobs,
        "reclaim_stale_queued_task_runs",
        lambda **_kwargs: order.append("queued") or [{"id": 43}],
    )
    monkeypatch.setattr(
        scheduler_jobs,
        "enqueue_task_run",
        lambda task_id: dispatched.append(task_id) or {"task_id": task_id},
    )

    result = scheduler_jobs.job_task_queue_reaper({"limit": 10})
    assert order == ["expired", "queued"]
    assert dispatched == [41, 43]
    assert result["expired_requeued"] == 1
    assert result["expired_failed"] == 1


def test_execution_context_supplies_token_and_renewal_thread_exits() -> None:
    calls: list[float] = []
    with task_execution_lease_context(task_id=51, execution_token="token-51"):
        assert current_task_execution_token(51) == "token-51"
        with task_lease_renewal(
            task_id=51,
            interval_seconds=0.01,
            lease_seconds=0.1,
            renew=lambda: calls.append(time.monotonic()) is None,
        ):
            time.sleep(0.035)
    count_after_exit = len(calls)
    time.sleep(0.03)
    assert count_after_exit >= 1
    assert len(calls) == count_after_exit
    assert current_task_execution_token(51) is None


def test_transient_renewal_errors_recover_before_local_lease_expiry() -> None:
    attempts = 0

    def renew() -> bool:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise OSError("temporary database error")
        return True

    with task_deadline_context(task_id=52, deadline_at=None, cancellation_check=lambda: False), task_lease_renewal(
        task_id=52,
        interval_seconds=0.01,
        lease_seconds=0.15,
        renew=renew,
    ) as handle:
        assert _wait_until(lambda: attempts >= 3)
        assert not handle.lost.is_set()
        task_checkpoint("unit.after_transient_renewal_error")


def test_continuous_renewal_errors_fail_closed_at_local_lease_expiry() -> None:
    def renew() -> bool:
        raise OSError("database unavailable")

    with task_deadline_context(task_id=53, deadline_at=None, cancellation_check=lambda: False), task_lease_renewal(
        task_id=53,
        interval_seconds=0.01,
        lease_seconds=0.06,
        renew=renew,
    ) as handle:
        assert _wait_until(handle.lost.is_set, timeout=0.5)
        with pytest.raises(TaskLeaseLost):
            task_checkpoint("unit.after_local_lease_expiry")


def test_expired_local_lease_suppresses_retry_and_all_terminal_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.workers import tasks as worker_tasks

    task = {"id": 54, "task_type": "unit.lease", "payload": {}, "status": "queued"}
    monkeypatch.setattr(worker_tasks, "get_task_run", lambda _task_id: {**task, "status": "running"})
    monkeypatch.setattr(worker_tasks, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_running",
        lambda _task_id, stage: {**task, "status": "running", "execution_token": "lease-token", "deadline_at": None},
    )
    def fail_after_lease_expiry(*_args: Any) -> dict[str, Any]:
        time.sleep(0.08)
        raise RuntimeError("handler failed after local lease expiry")

    def renewal_error(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("database unavailable")

    monkeypatch.setattr(worker_tasks, "get_task_handler", lambda _task_type: fail_after_lease_expiry)
    monkeypatch.setattr(worker_tasks, "renew_task_lease", renewal_error)
    monkeypatch.setattr(worker_tasks.task_reliability_config, "TASK_RUN_LEASE_RENEW_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(worker_tasks.task_reliability_config, "TASK_RUN_LEASE_SECONDS", 0.04)
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_succeeded",
        lambda *_args, **_kwargs: pytest.fail("lease-lost worker wrote succeeded"),
    )
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_failed",
        lambda *_args, **_kwargs: pytest.fail("lease-lost worker wrote failed"),
    )
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_retry_queued",
        lambda *_args, **_kwargs: pytest.fail("lease-lost worker wrote retry"),
    )
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_cancelled",
        lambda *_args, **_kwargs: pytest.fail("lease-lost worker wrote cancelled"),
    )

    assert worker_tasks.run_task_inline(54)["status"] == "running"


def test_lease_config_keeps_three_renewal_intervals_of_headroom() -> None:
    from src.config import task_reliability_config

    assert task_reliability_config.TASK_RUN_LEASE_SECONDS >= (
        3 * task_reliability_config.TASK_RUN_LEASE_RENEW_INTERVAL_SECONDS
    )


def _copy_launcher_fixture(tmp_path: Path, *, slow: bool) -> Path:
    source = Path("scripts/run_dramatiq_workers.sh")
    supervisor = tmp_path / source.name
    shutil.copy2(source, supervisor)
    child = tmp_path / "fixture_worker_child.sh"
    child.write_text(
        """#!/usr/bin/env bash
set -u
trap 'printf "%s\\n" CHILD_TERM >>"$EVENTS"; exit 143' TERM
printf 'child:%s\n' "$$" >>"$PIDS"
printf '%s\n' CHILD_START >>"$EVENTS"
if [[ "$WORKER_MODE" == normal ]]; then
  sleep 0.6
  printf '%s\n' CHILD_END >>"$EVENTS"
  exit 0
fi
while true; do sleep 0.05; done
""",
        encoding="utf-8",
    )
    child.chmod(0o755)
    worker = tmp_path / "run_dramatiq_worker.sh"
    mode = "slow" if slow else "normal"
    body = f"""#!/usr/bin/env bash
set -u
mode={mode!r}
script_dir="$(cd "$(dirname "${{BASH_SOURCE[0]}}")" && pwd)"
shutdown_requested=0

parent_on_term() {{
  printf '%s\n' PARENT_TERM >>"$EVENTS"
  shutdown_requested=1
}}
trap parent_on_term TERM
printf 'parent:%s\n' "$$" >>"$PIDS"

WORKER_MODE="$mode" "$script_dir/fixture_worker_child.sh" &
child_pid=$!

while kill -0 "$child_pid" 2>/dev/null; do
  wait "$child_pid" 2>/dev/null || true
done
wait "$child_pid" 2>/dev/null || true
while ((shutdown_requested == 0)); do sleep 0.05; done
printf '%s\n' PARENT_EXIT >>"$EVENTS"
"""
    worker.write_text(body, encoding="utf-8")
    worker.chmod(0o755)
    return supervisor


@pytest.mark.parametrize("slow", [False, True])
def test_six_queue_launcher_bounded_drain_and_kill_only_after_timeout(tmp_path: Path, slow: bool) -> None:
    supervisor = _copy_launcher_fixture(tmp_path, slow=slow)
    events = tmp_path / "events.log"
    env = {
        **os.environ,
        "EVENTS": str(events),
        "PIDS": str(tmp_path / "pids.log"),
        "PYTHON": sys.executable,
        "ASTOCK_WORKER_DRAIN_TIMEOUT_SECONDS": "1",
    }
    process = subprocess.Popen(["bash", str(supervisor)], env=env)  # noqa: S603,S607 - local fixture script
    pids_file = tmp_path / "pids.log"
    assert _wait_until(
        lambda: pids_file.exists() and len(pids_file.read_text(encoding="utf-8").splitlines()) == 12,
        timeout=3,
    )
    assert _wait_until(
        lambda: events.exists() and events.read_text(encoding="utf-8").splitlines().count("CHILD_START") == 6,
        timeout=3,
    )
    fixture_pids = [int(line.split(":", 1)[1]) for line in pids_file.read_text(encoding="utf-8").splitlines()]
    started = time.monotonic()
    process.terminate()
    process.wait(timeout=_SUPERVISOR_WAIT_HEADROOM_SECONDS)
    elapsed = time.monotonic() - started
    lines = events.read_text(encoding="utf-8").splitlines()

    assert lines.count("PARENT_TERM") == 6
    assert lines.count("CHILD_TERM") == 0
    assert lines.count("CHILD_START") == 6
    if slow:
        assert "PARENT_EXIT" not in lines
        assert "CHILD_END" not in lines
        assert 0.7 <= elapsed < 3
    else:
        assert lines.count("PARENT_EXIT") == 6
        assert lines.count("CHILD_END") == 6
        assert elapsed < 2
    assert _wait_until(lambda: all(not _pid_exists(pid) for pid in fixture_pids), timeout=2)


def test_migration_106_has_partial_index_analyze_and_lossy_guard() -> None:
    source = Path("alembic/versions/20260719_106_task_run_leases.py").read_text(encoding="utf-8")
    assert 'revision: str = "20260719_106"' in source
    assert 'down_revision: str | None = "20260718_105"' in source
    for column in ("execution_token", "worker_id", "lease_expires_at", "run_generation"):
        assert column in source
    assert "idx_task_runs_running_lease" in source
    assert "status = 'running'" in source
    assert "ANALYZE task_runs" in source
    assert "LOSSY" in source
    assert "ALLOW_LOSSY_DOWNGRADE_106" in source
