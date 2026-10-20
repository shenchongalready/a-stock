from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, time, timezone
from typing import Any, Iterator

import pytest

from src.schedulers import jobs as scheduler_jobs
from src.services.data_sync import scheduler_service as scheduler


pytestmark = pytest.mark.unit


class _Result:
    def __init__(self, row: dict[str, Any] | None) -> None:
        self.row = row

    def mappings(self) -> _Result:
        return self

    def one_or_none(self) -> dict[str, Any] | None:
        return self.row


@pytest.fixture(autouse=True)
def isolated_scheduler(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(scheduler, "_state", scheduler._SchedulerState())
    scheduler._clear_trade_calendar_cache()
    yield
    scheduler._clear_trade_calendar_cache()


def _alert_job() -> scheduler.JobDefinition:
    return scheduler.JobDefinition(
        name="alert_evaluation",
        handler=lambda _args: {"ok": True},
        interval_seconds=5 * 60,
        cron_weekdays=(0, 1, 2, 3, 4),
        skip_holidays=True,
        active_time_windows=((time(9, 30), time(11, 30)), (time(13), time(15))),
    )


def test_alert_legal_slot_matrix_uses_shanghai_windows_and_trade_day(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler, "_sse_trade_day", lambda day: day == date(2026, 7, 20))
    job = _alert_job()

    for hour, minute in ((9, 30), (11, 30), (13, 0), (15, 0)):
        current = datetime(2026, 7, 20, hour, minute)
        assert scheduler._scheduled_slot(job, current) == current
        assert scheduler._is_due(job, current) is True

    for current in (
        datetime(2026, 7, 20, 9, 25),
        datetime(2026, 7, 20, 11, 35),
        datetime(2026, 7, 20, 12, 30),
        datetime(2026, 7, 20, 15, 5),
    ):
        assert scheduler._scheduled_slot(job, current) is None
        assert scheduler._is_due(job, current) is False

    assert scheduler._scheduled_slot(job, datetime(2026, 7, 21, 10, 0)) is None
    assert scheduler._scheduled_slot(job, datetime(2026, 7, 25, 10, 0)) is None


def test_alert_next_run_skips_lunch_night_and_midweek_holiday(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_days = {date(2026, 7, 20), date(2026, 7, 22)}
    monkeypatch.setattr(scheduler, "_sse_trade_day", lambda day: day in open_days)
    job = _alert_job()

    assert scheduler._next_run_at(job, datetime(2026, 7, 20, 11, 35)) == datetime(2026, 7, 20, 13, 0)
    assert scheduler._next_run_at(job, datetime(2026, 7, 20, 15, 5)) == datetime(2026, 7, 22, 9, 30)


def test_friday_cron_replays_on_saturday_within_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claimed: list[datetime] = []
    finishes: list[tuple[str, dict[str, Any]]] = []
    handler_calls = 0

    def handler(_args: dict[str, Any]) -> dict[str, bool]:
        nonlocal handler_calls
        handler_calls += 1
        return {"ok": True}

    def claim(_job: scheduler.JobDefinition, slot: datetime, now: datetime) -> dict[str, Any]:
        claimed.append(slot)
        return {"id": 1, "claim_token": "new", "attempt_count": 1, "started_at": now, "scheduled_slot": slot}

    def finish(claim_row: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        finishes.append((kwargs["status"], kwargs["result_payload"]))
        return claim_row

    friday_slot = datetime(2026, 7, 24, 22, 0)
    saturday_restart = datetime(2026, 7, 25, 1, 0)
    monkeypatch.setattr(scheduler, "_sse_trade_day", lambda day: day == friday_slot.date())
    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", finish)
    job = scheduler.JobDefinition(
        name="trade-day-cron",
        handler=handler,
        cron_hour=22,
        cron_minute=0,
        cron_weekdays=(0, 1, 2, 3, 4),
        skip_holidays=True,
    )

    assert scheduler._scheduled_slot(job, saturday_restart) == friday_slot
    scheduler._run_due_jobs_with_advisory_lock([job], saturday_restart)

    assert claimed == [friday_slot]
    assert finishes == [("OK", {"ok": True})]
    assert handler_calls == 1


def test_friday_cron_over_grace_writes_one_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    claimed: list[datetime] = []
    finishes: list[tuple[str, dict[str, Any]]] = []
    friday_slot = datetime(2026, 7, 24, 22, 0)
    saturday_restart = datetime(2026, 7, 25, 5, 0, 1)

    def claim(_job: scheduler.JobDefinition, slot: datetime, now: datetime) -> dict[str, Any]:
        claimed.append(slot)
        return {"id": 1, "claim_token": "new", "attempt_count": 1, "started_at": now, "scheduled_slot": slot}

    def finish(claim_row: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        finishes.append((kwargs["status"], kwargs["result_payload"]))
        return claim_row

    monkeypatch.setattr(scheduler, "_sse_trade_day", lambda day: day == friday_slot.date())
    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", finish)
    job = scheduler.JobDefinition(
        name="trade-day-cron-overdue",
        handler=lambda _args: pytest.fail("over-grace cron must not run handler"),
        cron_hour=22,
        cron_minute=0,
        cron_weekdays=(0, 1, 2, 3, 4),
        skip_holidays=True,
    )

    scheduler._run_due_jobs_with_advisory_lock([job], saturday_restart)
    scheduler._run_due_jobs_with_advisory_lock([job], saturday_restart)

    assert claimed == [friday_slot]
    assert finishes == [("SKIPPED", {"reason": "misfire_grace_exceeded"})]


def test_holiday_takeover_fences_before_slot_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    friday_slot = datetime(2026, 7, 24, 22, 0)
    saturday_restart = datetime(2026, 7, 25, 1, 0)
    row: dict[str, Any] = {
        "id": 41,
        "job_name": "holiday-takeover",
        "triggered_by": "cron",
        "status": "RUNNING",
        "scheduled_slot": friday_slot,
        "owner_id": "dead-owner",
        "claim_token": "old-token",
        "attempt_count": 1,
        "started_at": friday_slot,
    }
    old_claim = dict(row)

    class Session:
        def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
            sql = " ".join(str(statement).split())
            if sql.startswith("INSERT INTO job_runs"):
                return _Result(None)
            if "SET owner_id = :owner_id" in sql:
                row.update(
                    owner_id=params["owner_id"],
                    claim_token=params["claim_token"],
                    attempt_count=row["attempt_count"] + 1,
                    started_at=params["started_at"],
                )
                return _Result(dict(row))
            if "SET status = :status" in sql:
                if row["claim_token"] == params["claim_token"] and row["status"] == "RUNNING":
                    row["status"] = params["status"]
                    return _Result(dict(row))
                return _Result(None)
            raise AssertionError(sql)

        def commit(self) -> None:
            return None

        def rollback(self) -> None:
            return None

        def invalidate(self) -> None:
            return None

        def close(self) -> None:
            return None

    @contextmanager
    def scope() -> Iterator[Session]:
        yield session

    session = Session()
    scheduler._state.owner_connection = session
    scheduler._state.owner_id = "new-owner"
    scheduler._state.takeover_slots[row["job_name"]] = friday_slot
    calendar_days: list[date] = []
    monkeypatch.setattr(scheduler, "session_scope", scope)
    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(
        scheduler,
        "_sse_trade_day",
        lambda day: calendar_days.append(day) or day == friday_slot.date(),
    )
    handler_calls: list[dict[str, Any]] = []
    job = scheduler.JobDefinition(
        name=row["job_name"],
        handler=lambda args: handler_calls.append(dict(args)) or {"ok": True},
        cron_hour=22,
        cron_minute=0,
        cron_weekdays=(0, 1, 2, 3, 4),
        skip_holidays=True,
    )

    scheduler._run_due_jobs_with_advisory_lock([job], saturday_restart)

    assert row["status"] == "OK"
    assert row["owner_id"] == "new-owner"
    assert row["claim_token"] != "old-token"
    assert row["attempt_count"] == 2
    assert calendar_days == [friday_slot.date()]
    assert handler_calls == [{scheduler.SCHEDULED_SLOT_ARG: friday_slot}]
    assert scheduler._state.takeover_slots == {}
    assert scheduler._finish_claimed_run(
        old_claim,
        status="OK",
        finished_at=saturday_restart,
        attempt_count=1,
        result_payload={},
        error_message=None,
    ) is None


def test_invalid_takeover_slot_is_claimed_then_skipped_and_cleared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invalid_lunch_slot = datetime(2026, 7, 20, 12, 0)
    now = datetime(2026, 7, 20, 12, 5)
    claimed: list[tuple[datetime, bool]] = []
    finishes: list[tuple[str, dict[str, Any]]] = []
    job = _alert_job()
    job.handler = lambda _args: pytest.fail("invalid takeover slot must not execute")
    scheduler._state.takeover_slots[job.name] = invalid_lunch_slot

    def claim(
        _job: scheduler.JobDefinition,
        slot: datetime,
        claimed_at: datetime,
        *,
        takeover: bool = False,
    ) -> dict[str, Any]:
        assert claimed_at == now
        claimed.append((slot, takeover))
        return {"id": 8, "claim_token": "new", "attempt_count": 2, "started_at": now, "scheduled_slot": slot}

    def finish(claim_row: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        finishes.append((kwargs["status"], kwargs["result_payload"]))
        return claim_row

    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(scheduler, "_owner_connection_alive", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_scheduled_run", claim)
    monkeypatch.setattr(scheduler, "_finish_claimed_run", finish)

    scheduler._run_due_jobs_with_advisory_lock([job], now)

    assert claimed == [(invalid_lunch_slot, True)]
    assert finishes == [("SKIPPED", {"reason": "invalid_scheduled_slot"})]
    assert scheduler._state.takeover_slots == {}


def test_calendar_cache_coalesces_jobs_and_recovers_after_short_failure_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[date] = []
    outcomes: list[BaseException | dict[str, Any]] = [RuntimeError("calendar down"), {"is_open": 1}]

    class Session:
        def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
            assert "exchange = 'SSE'" in str(statement)
            assert "is_open = 1" in str(statement)
            calls.append(params["cal_date"])
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return _Result(outcome)

    @contextmanager
    def scope() -> Iterator[Session]:
        yield Session()

    ticks = iter((100.0, 100.5, 102.0))
    monkeypatch.setattr(scheduler, "session_scope", scope)
    monkeypatch.setattr(scheduler.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(scheduler, "TRADE_CALENDAR_FAILURE_TTL_SECONDS", 1)

    target = date(2026, 7, 20)
    assert scheduler._sse_trade_day(target) is False
    assert scheduler._sse_trade_day(target) is False
    assert scheduler._sse_trade_day(target) is True
    assert calls == [target, target]


def test_two_rounds_of_49_jobs_share_one_calendar_query(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    class Session:
        def execute(self, _statement: Any, _params: dict[str, Any]) -> _Result:
            nonlocal calls
            calls += 1
            return _Result({"is_open": 1})

    @contextmanager
    def scope() -> Iterator[Session]:
        yield Session()

    monkeypatch.setattr(scheduler, "session_scope", scope)
    current = datetime(2026, 7, 20, 10, 0)
    jobs = [
        scheduler.JobDefinition(
            name=f"calendar-{index}",
            handler=lambda _args: {},
            interval_seconds=300,
            cron_weekdays=(0, 1, 2, 3, 4),
            skip_holidays=True,
        )
        for index in range(49)
    ]

    for _ in range(2):
        assert all(scheduler._scheduled_slot(job, current) == current for job in jobs)
    assert calls == 1


@pytest.mark.parametrize("row", [None, {"is_open": None}])
def test_missing_calendar_fails_closed(row: dict[str, Any] | None, monkeypatch: pytest.MonkeyPatch) -> None:
    class Session:
        def execute(self, _statement: Any, _params: dict[str, Any]) -> _Result:
            return _Result(row)

    @contextmanager
    def scope() -> Iterator[Session]:
        yield Session()

    monkeypatch.setattr(scheduler, "session_scope", scope)
    assert scheduler._scheduled_slot(_alert_job(), datetime(2026, 7, 20, 10, 0)) is None


def test_illegal_auto_slot_never_claims_but_manual_bypasses_calendar_and_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, Any]] = []
    job = _alert_job()
    job.handler = lambda args: seen.append(dict(args)) or {"ok": True}
    scheduler.register_job(job)
    monkeypatch.setattr(scheduler, "_sse_trade_day", lambda day: day == date(2026, 7, 20))
    monkeypatch.setattr(scheduler, "_ensure_owner", lambda _jobs: True)
    monkeypatch.setattr(
        scheduler,
        "_owner_connection_alive",
        lambda: pytest.fail("illegal automatic slot must not reach owner claim"),
    )
    monkeypatch.setattr(scheduler, "_record_run", lambda **_kwargs: {"id": 7})

    assert scheduler._run_due_jobs_with_advisory_lock([job], datetime(2026, 7, 20, 12, 0)) is True
    assert scheduler._run_due_jobs_with_advisory_lock([job], datetime(2026, 7, 21, 10, 0)) is True
    assert scheduler.trigger_job(job.name)["ok"] is True
    assert seen == [{}]
    assert job.args == {}


def test_claimed_slot_is_only_added_to_temporary_handler_args() -> None:
    received: list[dict[str, Any]] = []

    def handler(args: dict[str, Any]) -> dict[str, bool]:
        received.append(dict(args))
        args["public"] = "mutated"
        return {"ok": True}

    job = scheduler.JobDefinition(name="copy", handler=handler, args={"public": "stable"})
    slot = datetime(2026, 7, 20, 22, 0)
    ok, _, _, _ = scheduler._run_handler(job, scheduled_slot=slot)

    assert ok is True
    assert received == [{"public": "stable", scheduler.SCHEDULED_SLOT_ARG: slot}]
    assert job.args == {"public": "stable"}


@pytest.mark.parametrize(
    ("slot", "expected_date"),
    [
        (datetime(2026, 7, 18, 22, 0), "2026-07-18"),
        (datetime(2026, 7, 19, 22, 0), "2026-07-19"),
        (datetime(2026, 7, 18, 16, 0, tzinfo=timezone.utc), "2026-07-19"),
    ],
)
def test_fundamental_auto_payload_and_key_use_claimed_shanghai_date(
    slot: datetime,
    expected_date: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(scheduler_jobs.config_service, "is_system_tushare_configured", lambda: True)
    monkeypatch.setattr(
        scheduler_jobs,
        "_enqueue_scheduler_task",
        lambda **kwargs: captured.append(kwargs) or {"queued": True},
    )

    scheduler_jobs.job_postmarket_fundamental_incremental(
        {
            "_scheduled_slot": slot,
            "sync_mode": "vip_ann_date",
            "ann_date": "1999-01-01",
            "include_financial_indicator": False,
            "include_income": True,
            "include_balance": False,
            "include_cashflow": True,
        }
    )

    call = captured[0]
    assert call["payload"]["ann_date"] == expected_date
    assert f":{expected_date}:system:all" in call["idempotency_key"]
    assert call["payload"] | {
        "include_financial_indicator": False,
        "include_income": True,
        "include_balance": False,
        "include_cashflow": True,
    } == call["payload"]


def test_fundamental_manual_explicit_date_and_registration_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []
    registered: list[scheduler.JobDefinition] = []
    monkeypatch.setattr(scheduler_jobs.config_service, "is_system_tushare_configured", lambda: True)
    monkeypatch.setattr(
        scheduler_jobs,
        "_enqueue_scheduler_task",
        lambda **kwargs: captured.append(kwargs) or {"queued": True},
    )
    monkeypatch.setattr(scheduler_jobs, "register_job", registered.append)

    scheduler_jobs.job_postmarket_fundamental_incremental(
        {"sync_mode": "vip_ann_date", "ann_date": "2026-07-19"}
    )
    names = scheduler_jobs.register_default_jobs()
    fundamental = next(job for job in registered if job.name == "postmarket_fundamental_incremental")
    alert = next(job for job in registered if job.name == "alert_evaluation")

    assert captured[0]["payload"]["ann_date"] == "2026-07-19"
    assert ":2026-07-19:system:all" in captured[0]["idempotency_key"]
    assert len(names) == len(registered) == 52
    assert fundamental.cron_hour == 22 and fundamental.cron_minute == 0
    assert fundamental.cron_weekdays == (0, 1, 2, 3, 4, 5, 6)
    assert fundamental.skip_holidays is False
    assert alert.active_time_windows == ((time(9, 30), time(11, 30)), (time(13), time(15)))


def test_fundamental_legacy_fallback_ignores_invalid_ann_date(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[dict[str, Any]] = []
    slot = datetime(2026, 7, 19, 22, 0)
    monkeypatch.setattr(scheduler_jobs.config_service, "is_system_tushare_configured", lambda: True)
    monkeypatch.setattr(
        scheduler_jobs,
        "_enqueue_scheduler_task",
        lambda **kwargs: captured.append(kwargs) or {"queued": True},
    )

    scheduler_jobs.job_postmarket_fundamental_incremental(
        {
            scheduler.SCHEDULED_SLOT_ARG: slot,
            "sync_mode": "legacy_per_ts_code",
            "ann_date": "not-a-date",
            "ts_codes": ["000001.SZ"],
        }
    )

    assert captured[0]["payload"]["sync_mode"] == "legacy_per_ts_code"
    assert captured[0]["payload"]["ts_codes"] == ["000001.SZ"]
    assert "ann_date" not in captured[0]["payload"]
    assert ":2026-07-19:system:all" in captured[0]["idempotency_key"]
