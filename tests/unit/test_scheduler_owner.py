from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from src.services.data_sync import scheduler_service as scheduler


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def isolated_scheduler_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(scheduler, "_state", scheduler._SchedulerState())
    yield
    connection = scheduler._state.owner_connection
    if connection is not None:
        try:
            scheduler._release_owner_connection(invalidate=True)
        except Exception:
            pass


class _Result:
    def __init__(self, *, scalar: Any = None, row: dict[str, Any] | None = None, rows: list[dict[str, Any]] | None = None) -> None:
        self.scalar = scalar
        self.row = row
        self.rows = rows or []

    def scalar_one(self) -> Any:
        return self.scalar

    def mappings(self) -> _Result:
        return self

    def one_or_none(self) -> dict[str, Any] | None:
        return self.row

    def all(self) -> list[dict[str, Any]]:
        return self.rows


def _scope(session: Any):
    @contextmanager
    def context() -> Iterator[Any]:
        yield session

    return context


def _job(name: str = "probe", **kwargs: Any) -> scheduler.JobDefinition:
    return scheduler.JobDefinition(name=name, handler=kwargs.pop("handler", lambda _args: {"ok": True}), **kwargs)


def test_cron_and_interval_slots_are_stable_and_exact() -> None:
    now = datetime(2026, 7, 20, 12, 34, 56)
    cron = _job(cron_hour=12, cron_minute=30)
    interval_a = _job("interval-a", interval_seconds=300)
    interval_b = _job("interval-b", interval_seconds=300)

    assert scheduler._scheduled_slot(cron, now) == datetime(2026, 7, 20, 12, 30)
    expected_epoch = int(now.timestamp()) // 300 * 300
    assert scheduler._scheduled_slot(interval_a, now).timestamp() == expected_epoch
    assert scheduler._scheduled_slot(interval_a, now) == scheduler._scheduled_slot(interval_b, now)


def test_hydrated_timestamptz_compares_with_local_naive_slots() -> None:
    job = _job(interval_seconds=300)
    local_slot = datetime(2026, 7, 20, 12, 0)
    job.last_run_at = datetime.fromtimestamp(local_slot.timestamp() + 30, tz=timezone.utc)
    job.last_scheduled_slot = datetime.fromtimestamp(local_slot.timestamp(), tz=timezone.utc)

    assert scheduler._has_run_for_slot(job, local_slot) is True
    assert scheduler._next_run_at(job, local_slot + timedelta(seconds=10)) == local_slot + timedelta(minutes=5)


def test_three_contenders_have_exactly_one_session_lock_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    class LockServer:
        holder: Any | None = None

    server = LockServer()

    class Connection:
        def __init__(self) -> None:
            self.invalidated = False
            self.closed = False

        def execute(self, statement: Any, _params: Any = None) -> _Result:
            sql = " ".join(str(statement).split())
            if "pg_try_advisory_lock" in sql:
                if server.holder is None:
                    server.holder = self
                    return _Result(scalar=True)
                return _Result(scalar=False)
            if "pg_advisory_unlock" in sql:
                held = server.holder is self
                if held:
                    server.holder = None
                return _Result(scalar=held)
            return _Result(scalar=1)

        def commit(self) -> None:
            return None

        def invalidate(self) -> None:
            self.invalidated = True
            if server.holder is self:
                server.holder = None

        def close(self) -> None:
            self.closed = True

    class Engine:
        def connect(self) -> Connection:
            return Connection()

    monkeypatch.setattr(scheduler, "get_engine", lambda: Engine())
    monkeypatch.setattr(scheduler, "_hydrate_recent_runs", lambda _jobs: None)
    states = [scheduler._SchedulerState() for _ in range(3)]
    acquired: list[bool] = []
    for state in states:
        monkeypatch.setattr(scheduler, "_state", state)
        acquired.append(scheduler._try_acquire_owner([]))

    assert acquired == [True, False, False]
    assert server.holder is states[0].owner_connection
    monkeypatch.setattr(scheduler, "_state", states[0])
    scheduler._release_owner_connection()
    assert server.holder is None


def test_first_owner_hydrates_48_jobs_with_one_batch_query(monkeypatch: pytest.MonkeyPatch) -> None:
    slot = datetime(2026, 7, 20, 9, 30, tzinfo=timezone.utc)
    finished = slot + timedelta(seconds=45)

    class Session:
        def __init__(self) -> None:
            self.calls: list[tuple[str, Any]] = []

        def execute(self, statement: Any, params: Any) -> _Result:
            self.calls.append((" ".join(str(statement).split()), params))
            return _Result(
                rows=[
                    {
                        "job_name": "job-00",
                        "last_run_at": finished,
                        "last_scheduled_slot": slot,
                        "running_slot": None,
                    }
                ]
            )

    session = Session()
    monkeypatch.setattr(scheduler, "session_scope", _scope(session))
    jobs = [_job(f"job-{index:02d}", interval_seconds=300) for index in range(48)]

    scheduler._hydrate_recent_runs(jobs)

    assert len(session.calls) == 1
    assert session.calls[0][1]["job_names"] == sorted(job.name for job in jobs)
    assert "ANY(CAST(:job_names AS varchar[]))" in session.calls[0][0]
    assert "MAX(finished_at)" in session.calls[0][0]
    assert "AS last_scheduled_slot" in session.calls[0][0]
    assert "WHERE triggered_by = 'cron' AND status <> 'RUNNING'" in session.calls[0][0]
    assert "WHERE triggered_by = 'cron' AND status = 'RUNNING'" in session.calls[0][0]
    assert jobs[0].last_run_at == finished
    assert jobs[0].last_scheduled_slot == slot
    assert all(job.last_run_at is None for job in jobs[1:])
    assert all(job.last_scheduled_slot is None for job in jobs[1:])


def test_restart_hydration_prevents_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    slot = datetime(2026, 7, 20, 12, 0)
    job = _job(interval_seconds=300)

    class Session:
        def execute(self, _statement: Any, _params: Any) -> _Result:
            return _Result(
                rows=[
                    {
                        "job_name": job.name,
                        "last_run_at": slot + timedelta(seconds=20),
                        "last_scheduled_slot": slot,
                        "running_slot": None,
                    }
                ]
            )

    monkeypatch.setattr(scheduler, "session_scope", _scope(Session()))
    scheduler._hydrate_recent_runs([job])
    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(
        scheduler,
        "_claim_scheduled_run",
        lambda *_args: pytest.fail("hydrated current slot must not be claimed"),
    )

    assert scheduler._run_due_jobs_with_advisory_lock([job], slot + timedelta(seconds=10)) is True


def test_hydration_does_not_hide_dead_owner_running_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    slot = datetime(2026, 7, 20, 12, 0)
    job = _job(interval_seconds=300)

    class Session:
        def execute(self, statement: Any, _params: Any) -> _Result:
            assert "AS last_scheduled_slot" in " ".join(str(statement).split())
            return _Result(
                rows=[
                    {
                        "job_name": job.name,
                        "last_run_at": None,
                        "last_scheduled_slot": None,
                        "running_slot": slot,
                    }
                ]
            )

    monkeypatch.setattr(scheduler, "session_scope", _scope(Session()))
    scheduler._hydrate_recent_runs([job])
    assert job.last_run_at is None
    assert job.last_scheduled_slot is None
    assert scheduler._state.takeover_slots == {job.name: slot}
    assert scheduler._is_due(job, slot + timedelta(seconds=10)) is True


def test_dead_owner_running_slot_is_taken_over_even_after_schedule_day(monkeypatch: pytest.MonkeyPatch) -> None:
    old_slot = datetime(2026, 7, 20, 20, 0)
    now = datetime(2026, 7, 21, 8, 0)
    job = _job("daily", cron_hour=20, cron_minute=0, misfire_grace_seconds=24 * 3600)
    scheduler._state.takeover_slots[job.name] = old_slot
    seen: list[datetime] = []

    def claim(
        _job: scheduler.JobDefinition,
        slot: datetime,
        claimed_at: datetime,
        *,
        takeover: bool = False,
    ) -> dict[str, Any]:
        assert takeover is True
        seen.append(slot)
        return {"id": 1, "claim_token": "new", "attempt_count": 2, "started_at": claimed_at, "scheduled_slot": slot}

    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", lambda claim, **_kwargs: claim)

    scheduler._run_due_jobs_with_advisory_lock([job], now)

    assert seen == [old_slot]
    assert scheduler._state.takeover_slots == {}


def test_same_slot_claim_runs_one_handler_but_different_slots_each_run(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[datetime] = []
    claimed: set[tuple[str, datetime]] = set()

    def handler(_args: dict[str, Any]) -> dict[str, bool]:
        calls.append(datetime.now())
        return {"ok": True}

    def claim(job: scheduler.JobDefinition, slot: datetime, now: datetime) -> dict[str, Any] | None:
        key = (job.name, slot)
        if key in claimed:
            return None
        claimed.add(key)
        return {
            "id": len(claimed),
            "claim_token": f"token-{len(claimed)}",
            "attempt_count": 1,
            "started_at": now,
            "scheduled_slot": slot,
        }

    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", lambda claim, **_kwargs: claim)
    first = datetime(2026, 7, 20, 12, 0, 5)
    first_job = _job("shared", handler=handler, interval_seconds=60)
    conflict_job = _job("shared", handler=handler, interval_seconds=60)
    next_slot_job = _job("shared", handler=handler, interval_seconds=60)

    scheduler._run_due_jobs_with_advisory_lock([first_job], first)
    scheduler._run_due_jobs_with_advisory_lock([conflict_job], first)
    scheduler._run_due_jobs_with_advisory_lock(
        [next_slot_job],
        first + timedelta(minutes=1),
    )

    assert len(calls) == 2
    assert len(claimed) == 2
    expected_first_slot = scheduler._scheduled_slot(conflict_job, first)
    assert conflict_job.last_run_at is None
    assert conflict_job.last_scheduled_slot == expected_first_slot


def test_owner_takeover_replaces_token_and_old_token_cannot_finish(monkeypatch: pytest.MonkeyPatch) -> None:
    slot = datetime(2026, 7, 20, 12, 0)
    row: dict[str, Any] = {
        "id": 7,
        "job_name": "probe",
        "triggered_by": "cron",
        "status": "RUNNING",
        "scheduled_slot": slot,
        "owner_id": "dead-owner",
        "claim_token": "old-token",
        "attempt_count": 1,
        "started_at": slot,
    }
    old_claim = dict(row)

    class Session:
        commits = 0

        def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
            sql = " ".join(str(statement).split())
            if sql.startswith("INSERT INTO job_runs"):
                return _Result(row=None)
            if "SET owner_id = :owner_id" in sql:
                if row["status"] == "RUNNING" and row["owner_id"] != params["owner_id"]:
                    row.update(
                        owner_id=params["owner_id"],
                        claim_token=params["claim_token"],
                        attempt_count=row["attempt_count"] + 1,
                        started_at=params["started_at"],
                    )
                    return _Result(row=dict(row))
                return _Result(row=None)
            if "SET status = :status" in sql:
                if row["id"] == params["id"] and row["claim_token"] == params["claim_token"] and row["status"] == "RUNNING":
                    row["status"] = params["status"]
                    return _Result(row=dict(row))
                return _Result(row=None)
            raise AssertionError(sql)

        def commit(self) -> None:
            self.commits += 1

        def rollback(self) -> None:
            return None

        def invalidate(self) -> None:
            return None

        def close(self) -> None:
            return None

    session = Session()
    monkeypatch.setattr(scheduler, "session_scope", _scope(session))
    scheduler._state.owner_connection = session
    scheduler._state.owner_id = "new-owner"
    new_claim = scheduler._claim_scheduled_run(_job(), slot, slot + timedelta(seconds=5))

    assert new_claim is not None
    assert new_claim["owner_id"] == "new-owner"
    assert new_claim["claim_token"] != "old-token"
    assert new_claim["attempt_count"] == 2
    assert session.commits == 1
    assert scheduler._finish_claimed_run(
        old_claim,
        status="OK",
        finished_at=slot + timedelta(seconds=10),
        attempt_count=1,
        result_payload={},
        error_message=None,
    ) is None
    assert scheduler._finish_claimed_run(
        new_claim,
        status="OK",
        finished_at=slot + timedelta(seconds=10),
        attempt_count=2,
        result_payload={},
        error_message=None,
    )["status"] == "OK"


def test_misfire_grace_boundary_runs_and_overage_skips_once(monkeypatch: pytest.MonkeyPatch) -> None:
    handler_calls = 0
    finishes: list[tuple[str, Any]] = []

    def handler(_args: dict[str, Any]) -> dict[str, bool]:
        nonlocal handler_calls
        handler_calls += 1
        return {"ok": True}

    def claim(_job: scheduler.JobDefinition, slot: datetime, now: datetime) -> dict[str, Any]:
        return {"id": len(finishes) + 1, "claim_token": "t", "attempt_count": 1, "started_at": now, "scheduled_slot": slot}

    def finish(claim: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        finishes.append((kwargs["status"], kwargs["result_payload"]))
        return claim

    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", finish)
    boundary = datetime(2026, 7, 20, 12, 0)
    scheduler._run_due_jobs_with_advisory_lock(
        [_job("boundary", handler=handler, cron_hour=6, cron_minute=0, misfire_grace_seconds=6 * 3600)],
        boundary,
    )
    scheduler._run_due_jobs_with_advisory_lock(
        [_job("over", handler=handler, cron_hour=6, cron_minute=0, misfire_grace_seconds=6 * 3600)],
        boundary + timedelta(seconds=1),
    )

    assert handler_calls == 1
    assert finishes[0][0] == "OK"
    assert finishes[1] == ("SKIPPED", {"reason": "misfire_grace_exceeded"})


def test_cron_crosses_midnight_and_only_chases_latest_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    handler_calls = 0
    claimed_slots: list[datetime] = []
    finishes: list[str] = []

    def handler(_args: dict[str, Any]) -> dict[str, bool]:
        nonlocal handler_calls
        handler_calls += 1
        return {"ok": True}

    def claim(_job: scheduler.JobDefinition, slot: datetime, now: datetime) -> dict[str, Any]:
        claimed_slots.append(slot)
        return {
            "id": len(claimed_slots),
            "claim_token": f"token-{len(claimed_slots)}",
            "attempt_count": 1,
            "started_at": now,
            "scheduled_slot": slot,
        }

    def finish(claim: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        finishes.append(kwargs["status"])
        return claim

    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", finish)
    within = _job(
        "within",
        handler=handler,
        cron_hour=23,
        cron_minute=59,
        misfire_grace_seconds=6 * 60,
    )
    overdue = _job(
        "overdue",
        handler=handler,
        cron_hour=23,
        cron_minute=59,
        misfire_grace_seconds=6 * 60,
    )

    scheduler._run_due_jobs_with_advisory_lock([within], datetime(2026, 7, 21, 0, 5))
    scheduler._run_due_jobs_with_advisory_lock([overdue], datetime(2026, 7, 21, 0, 6, 1))
    scheduler._run_due_jobs_with_advisory_lock([overdue], datetime(2026, 7, 21, 0, 6, 2))

    expected_slot = datetime(2026, 7, 20, 23, 59)
    assert claimed_slots == [expected_slot, expected_slot]
    assert handler_calls == 1
    assert finishes == ["OK", "SKIPPED"]
    assert within.last_scheduled_slot == expected_slot
    assert within.last_run_at is not None and within.last_run_at != expected_slot
    assert overdue.last_scheduled_slot == expected_slot
    assert overdue.last_run_at == datetime(2026, 7, 21, 0, 6, 1)


def test_manual_trigger_twice_writes_two_null_slot_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[dict[str, Any]] = []
    handler_calls = 0
    auto_claims = 0

    def handler(_args: dict[str, Any]) -> dict[str, bool]:
        nonlocal handler_calls
        handler_calls += 1
        return {"ok": True}

    job = _job("manual", handler=handler, cron_hour=9, cron_minute=30)
    scheduler.register_job(job)
    record_run_source = inspect.getsource(scheduler._record_run)

    def record(**kwargs: Any) -> dict[str, Any]:
        recorded.append(kwargs)
        return {"id": len(recorded)}

    monkeypatch.setattr(scheduler, "_record_run", record)
    assert scheduler.trigger_job(job.name)["log_id"] == 1
    assert scheduler.trigger_job(job.name)["log_id"] == 2
    assert job.last_run_at == recorded[-1]["finished_at"]
    assert job.last_scheduled_slot is None

    def claim(_job: scheduler.JobDefinition, slot: datetime, now: datetime) -> dict[str, Any]:
        nonlocal auto_claims
        auto_claims += 1
        return {
            "id": 10,
            "claim_token": "auto-token",
            "attempt_count": 1,
            "started_at": now,
            "scheduled_slot": slot,
        }

    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", lambda claim, **_kwargs: claim)
    automatic_now = datetime(2020, 1, 2, 9, 30)
    scheduler._run_due_jobs_with_advisory_lock([job], automatic_now)
    scheduler._run_due_jobs_with_advisory_lock([job], automatic_now + timedelta(seconds=1))

    assert [row["triggered_by"] for row in recorded] == ["manual", "manual"]
    assert handler_calls == 3
    assert auto_claims == 1
    assert job.last_scheduled_slot == automatic_now.replace(second=0, microsecond=0)
    assert job.last_run_at is not None and job.last_run_at != job.last_scheduled_slot
    assert "NULL, NULL, NULL" in record_run_source


def test_aware_historical_running_slot_finishes_after_naive_takeover(monkeypatch: pytest.MonkeyPatch) -> None:
    aware_slot = datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc)
    naive_now = datetime.fromtimestamp(aware_slot.timestamp() + 5 * 60)
    row: dict[str, Any] = {
        "id": 17,
        "job_name": "aware-takeover",
        "triggered_by": "cron",
        "status": "RUNNING",
        "scheduled_slot": aware_slot,
        "owner_id": "dead-owner",
        "claim_token": "old-token",
        "attempt_count": 1,
        "started_at": aware_slot,
    }
    old_claim = dict(row)

    class Session:
        def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
            sql = " ".join(str(statement).split())
            if sql.startswith("INSERT INTO job_runs"):
                return _Result(row=None)
            if "SET owner_id = :owner_id" in sql:
                row.update(
                    owner_id=params["owner_id"],
                    claim_token=params["claim_token"],
                    attempt_count=row["attempt_count"] + 1,
                    started_at=params["started_at"],
                )
                return _Result(row=dict(row))
            if "SET status = :status" in sql:
                if (
                    row["id"] == params["id"]
                    and row["claim_token"] == params["claim_token"]
                    and row["status"] == "RUNNING"
                ):
                    row["status"] = params["status"]
                    return _Result(row=dict(row))
                return _Result(row=None)
            raise AssertionError(sql)

        def commit(self) -> None:
            return None

        def rollback(self) -> None:
            return None

        def invalidate(self) -> None:
            return None

        def close(self) -> None:
            return None

    session = Session()
    job = _job("aware-takeover", interval_seconds=300, misfire_grace_seconds=10 * 60)
    scheduler._state.owner_connection = session
    scheduler._state.owner_id = "new-owner"
    scheduler._state.takeover_slots[job.name] = aware_slot
    monkeypatch.setattr(scheduler, "session_scope", _scope(session))
    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)

    scheduler._run_due_jobs_with_advisory_lock([job], naive_now)

    assert row["status"] == "OK"
    assert row["owner_id"] == "new-owner"
    assert row["claim_token"] != "old-token"
    assert row["attempt_count"] == 2
    assert scheduler._state.takeover_slots == {}
    assert job.last_scheduled_slot == aware_slot
    assert job.last_run_at is not None and job.last_run_at.timestamp() != aware_slot.timestamp()
    assert scheduler._finish_claimed_run(
        old_claim,
        status="OK",
        finished_at=naive_now,
        attempt_count=1,
        result_payload={},
        error_message=None,
    ) is None


def test_unlock_failure_invalidates_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    class Connection:
        invalidated = False
        closed = False

        def execute(self, statement: Any, _params: Any = None) -> _Result:
            if "pg_advisory_unlock" in str(statement):
                raise RuntimeError("disconnect")
            return _Result(scalar=True)

        def commit(self) -> None:
            return None

        def invalidate(self) -> None:
            self.invalidated = True

        def close(self) -> None:
            self.closed = True

    connection = Connection()
    scheduler._state.owner_connection = connection
    scheduler._release_owner_connection()
    assert connection.invalidated is True
    assert connection.closed is True
    assert scheduler._state.owner_connection is None


def test_handler_runs_between_short_claim_and_finish_transactions(monkeypatch: pytest.MonkeyPatch) -> None:
    transaction_open = False
    events: list[str] = []

    class OwnerConnection:
        in_transaction = False

        def execute(self, statement: Any, _params: Any = None) -> _Result:
            self.in_transaction = True
            if "pg_advisory_unlock" in str(statement):
                return _Result(scalar=True)
            return _Result(scalar=1)

        def commit(self) -> None:
            self.in_transaction = False

        def invalidate(self) -> None:
            self.in_transaction = False

        def close(self) -> None:
            self.in_transaction = False

    owner = OwnerConnection()
    scheduler._state.owner_connection = owner

    def claim(_job: scheduler.JobDefinition, slot: datetime, now: datetime) -> dict[str, Any]:
        nonlocal transaction_open
        transaction_open = True
        events.append("claim")
        transaction_open = False
        return {"id": 1, "claim_token": "t", "attempt_count": 1, "started_at": now, "scheduled_slot": slot}

    def handler(_args: dict[str, Any]) -> dict[str, bool]:
        assert transaction_open is False
        assert owner.in_transaction is False
        events.append("handler")
        return {"ok": True}

    def finish(claim: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        nonlocal transaction_open
        transaction_open = True
        events.append("finish")
        transaction_open = False
        return claim

    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", finish)
    scheduler._run_due_jobs_with_advisory_lock(
        [_job(handler=handler, interval_seconds=60)],
        datetime(2026, 7, 20, 12, 0, 1),
    )
    assert events == ["claim", "handler", "finish"]


def test_embedded_scheduler_defaults_false() -> None:
    source = (ROOT / "src/main.py").read_text(encoding="utf-8")
    runner = (ROOT / "src/schedulers/runner.py").read_text(encoding="utf-8")
    launcher = (ROOT / "scripts/run_scheduler.sh").read_text(encoding="utf-8")
    assert 'env_flag("ASTOCK_SCHEDULER_EMBEDDED", "false")' in source
    assert "register_default_jobs()" in runner and "start_scheduler()" in runner
    assert "-m src.schedulers.runner" in launcher


def test_claim_and_terminal_sql_enforce_slot_uniqueness_and_fencing() -> None:
    claim_source = inspect.getsource(scheduler._claim_scheduled_run)
    finish_source = inspect.getsource(scheduler._finish_claimed_run)

    assert "ON CONFLICT (job_name, scheduled_slot)" in claim_source
    assert "triggered_by = 'cron' AND scheduled_slot IS NOT NULL" in claim_source
    assert "status = 'RUNNING'" in claim_source
    assert "owner_id IS DISTINCT FROM :owner_id" in claim_source
    assert "attempt_count = attempt_count + 1" in claim_source
    assert "WHERE id = :id" in finish_source
    assert "claim_token = :claim_token" in finish_source
    assert "status = 'RUNNING'" in finish_source
    assert scheduler.SCHEDULER_ADVISORY_LOCK_ID == 6502002


def test_default_job_registration_shape_tracks_k27_calendar_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.schedulers.jobs import register_default_jobs

    register_default_jobs()
    rows = []
    for job in sorted(scheduler._state.jobs.values(), key=lambda item: item.name):
        rows.append(
            [
                job.name,
                job.handler.__name__,
                job.cron_hour,
                job.cron_minute,
                list(job.cron_weekdays) if job.cron_weekdays else None,
                job.interval_seconds,
                job.enabled,
                job.max_retries,
                job.skip_holidays,
                job.args,
            ]
        )
    encoded = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()

    # Issue #11 adds read-only factor-direction and derived-freshness jobs.
    assert len(rows) == 52
    assert hashlib.sha256(encoded).hexdigest() == "63ca3482a57346c30dbe50dc1296a9c925ee1c157a6b7a07fff880290bafc48b"
    assert all(job.misfire_grace_seconds == 6 * 3600 for job in scheduler._state.jobs.values())


def _load_migration() -> Any:
    path = ROOT / "alembic/versions/20260718_105_scheduler_slot_claims.py"
    spec = importlib.util.spec_from_file_location("migration_105", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_105_is_unique_head_and_schema_snapshot_matches() -> None:
    migration = _load_migration()
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
    schema = (ROOT / "src/infrastructure/schema.py").read_text(encoding="utf-8")
    migration_source = (ROOT / "alembic/versions/20260718_105_scheduler_slot_claims.py").read_text(encoding="utf-8")

    assert script.get_heads() == ["20260902_116"]
    assert migration.down_revision == "20260718_104"
    assert "scheduled_slot TIMESTAMPTZ" in schema
    assert "owner_id VARCHAR(160)" in schema
    assert "claim_token VARCHAR(64)" in schema
    assert "uq_job_runs_cron_slot" in schema
    assert "WHERE triggered_by = 'cron' AND scheduled_slot IS NOT NULL" in schema
    assert "ANALYZE job_runs" in migration_source


def test_migration_105_lossy_downgrade_requires_explicit_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load_migration()
    monkeypatch.delenv("ALLOW_LOSSY_DOWNGRADE_105", raising=False)
    with pytest.raises(RuntimeError, match="ALLOW_LOSSY_DOWNGRADE_105=1"):
        migration.downgrade()

    calls: list[tuple[str, str]] = []
    monkeypatch.setenv("ALLOW_LOSSY_DOWNGRADE_105", "1")
    monkeypatch.setattr(migration.op, "drop_index", lambda name, table_name: calls.append(("index", name)))
    monkeypatch.setattr(migration.op, "drop_column", lambda table, name: calls.append(("column", name)))
    migration.downgrade()
    assert calls == [
        ("index", "uq_job_runs_cron_slot"),
        ("column", "claim_token"),
        ("column", "owner_id"),
        ("column", "scheduled_slot"),
    ]
