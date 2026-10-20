"""Lightweight scheduler with one PostgreSQL owner and fenced slot claims."""
from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time as datetime_time, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.infrastructure.postgres import get_engine, session_scope

logger = logging.getLogger(__name__)

# Rolling-version protocol constant.  Old and new scheduler processes must
# contend on the same PostgreSQL advisory lock during deployment.
SCHEDULER_ADVISORY_LOCK_ID = 6502002
SCHEDULER_OWNER_RETRY_SECONDS = 5
DEFAULT_MISFIRE_GRACE_SECONDS = 6 * 60 * 60
JOB_RUN_PAYLOAD_MAX_BYTES = 4000
SCHEDULED_SLOT_ARG = "_scheduled_slot"
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
TRADE_CALENDAR_SUCCESS_TTL_SECONDS = 6 * 60 * 60
TRADE_CALENDAR_FAILURE_TTL_SECONDS = 30
TRADE_CALENDAR_CACHE_MAX_DATES = 64

JobHandler = Callable[[dict[str, Any]], dict[str, Any] | None]


@dataclass
class JobDefinition:
    name: str
    handler: JobHandler
    description: str = ""
    cron_minute: int | None = None
    cron_hour: int | None = None
    cron_weekdays: tuple[int, ...] | None = None
    interval_seconds: int | None = None
    enabled: bool = True
    max_retries: int = 0
    skip_holidays: bool = False
    last_run_at: datetime | None = None
    args: dict[str, Any] = field(default_factory=dict)
    misfire_grace_seconds: int = DEFAULT_MISFIRE_GRACE_SECONDS
    # Internal automatic-scheduling constraint.  It intentionally stays out
    # of the public scheduler response/request contract.
    active_time_windows: tuple[tuple[datetime_time, datetime_time], ...] | None = None
    # Internal correctness watermark.  Keep it separate from last_run_at,
    # which is the true completion time exposed by scheduler status.
    last_scheduled_slot: datetime | None = None


def _new_owner_id() -> str:
    host = socket.gethostname()[:80] or "unknown-host"
    return f"{host}:{os.getpid()}:{uuid.uuid4().hex}"[:160]


class _SchedulerState:
    def __init__(self) -> None:
        self.jobs: dict[str, JobDefinition] = {}
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.owner_connection: Any | None = None
        self.owner_id = _new_owner_id()
        self.owner_since: datetime | None = None
        self.owner_hydrated = False
        self.takeover_slots: dict[str, datetime] = {}


_state = _SchedulerState()
_trade_calendar_cache: dict[date, tuple[bool, float]] = {}
_trade_calendar_cache_lock = threading.Lock()


def _shanghai_now_naive() -> datetime:
    """Return the scheduler wall clock without depending on host timezone."""
    return datetime.now(SHANGHAI_TZ).replace(tzinfo=None)


def _clear_trade_calendar_cache() -> None:
    """Test/maintenance hook; normal expiry is entirely TTL-driven."""
    with _trade_calendar_cache_lock:
        _trade_calendar_cache.clear()


def _cache_trade_day(day: date, is_open: bool, *, ttl_seconds: int, now: float) -> None:
    if day not in _trade_calendar_cache and len(_trade_calendar_cache) >= TRADE_CALENDAR_CACHE_MAX_DATES:
        oldest_day = min(_trade_calendar_cache, key=lambda item: _trade_calendar_cache[item][1])
        _trade_calendar_cache.pop(oldest_day, None)
    _trade_calendar_cache[day] = (is_open, now + max(int(ttl_seconds), 1))


def _sse_trade_day(day: date) -> bool:
    """Return the authoritative SSE open flag, failing closed on missing data.

    The lock deliberately covers the single database read.  Scheduler ticks
    are cheap, while coalescing simultaneous status/owner checks prevents a
    cache-miss stampede from turning into one query per registered job.
    """
    now = time.monotonic()
    with _trade_calendar_cache_lock:
        cached = _trade_calendar_cache.get(day)
        if cached is not None and cached[1] > now:
            return cached[0]
        try:
            with session_scope() as session:
                row = session.execute(
                    text(
                        """
                        SELECT MAX(CASE WHEN is_open = 1 THEN 1 ELSE 0 END) AS is_open
                        FROM trade_calendar
                        WHERE exchange = 'SSE' AND cal_date = :cal_date
                        """
                    ),
                    {"cal_date": day},
                ).mappings().one_or_none()
            value = row.get("is_open") if row is not None else None
        except Exception:  # noqa: BLE001
            logger.warning("scheduler SSE trade calendar lookup failed cal_date=%s", day, exc_info=True)
            _cache_trade_day(
                day,
                False,
                ttl_seconds=TRADE_CALENDAR_FAILURE_TTL_SECONDS,
                now=now,
            )
            return False
        if value is None:
            logger.warning("scheduler SSE trade calendar missing cal_date=%s", day)
            _cache_trade_day(
                day,
                False,
                ttl_seconds=TRADE_CALENDAR_FAILURE_TTL_SECONDS,
                now=now,
            )
            return False
        is_open = bool(value)
        _cache_trade_day(
            day,
            is_open,
            ttl_seconds=TRADE_CALENDAR_SUCCESS_TTL_SECONDS,
            now=now,
        )
        return is_open


def register_job(job: JobDefinition) -> None:
    with _state.lock:
        _state.jobs[job.name] = job
    logger.info("scheduler register job=%s enabled=%s", job.name, job.enabled)


def list_jobs() -> list[dict[str, Any]]:
    now = _shanghai_now_naive()
    with _state.lock:
        rows = [
            {
                "name": job.name,
                "description": job.description,
                "enabled": job.enabled,
                "cron_hour": job.cron_hour,
                "cron_minute": job.cron_minute,
                "cron_weekdays": list(job.cron_weekdays) if job.cron_weekdays else None,
                "interval_seconds": job.interval_seconds,
                "skip_holidays": job.skip_holidays,
                "max_retries": job.max_retries,
                "last_run_at": job.last_run_at.isoformat() if job.last_run_at else None,
                "next_run_at": (
                    next_run.isoformat(timespec="seconds")
                    if (next_run := _next_run_at(job, now))
                    else None
                ),
                "schedule_summary": _schedule_summary(job),
                "args": job.args,
            }
            for job in _state.jobs.values()
        ]
    return sorted(rows, key=lambda row: row["name"])


def _schedule_summary(job: JobDefinition) -> str:
    if job.interval_seconds is not None:
        return f"every {max(round(int(job.interval_seconds) / 60), 1)} min"
    hour = "*" if job.cron_hour is None else str(job.cron_hour).zfill(2)
    minute = "*" if job.cron_minute is None else str(job.cron_minute).zfill(2)
    weekdays = "daily" if job.cron_weekdays is None else ",".join(map(str, job.cron_weekdays))
    return f"{hour}:{minute} weekdays={weekdays}"


def _next_run_at(job: JobDefinition, now: datetime | None = None) -> datetime | None:
    current = (now or _shanghai_now_naive()).replace(microsecond=0)
    if not job.enabled:
        return None
    if job.interval_seconds is not None:
        slot = _interval_slot(job, current)
        interval = max(int(job.interval_seconds), 1)
        if not (job.skip_holidays or job.cron_weekdays is not None or job.active_time_windows):
            if not _has_run_for_slot(job, slot):
                return slot
            return slot + timedelta(seconds=interval)
        for _ in range((8 * 24 * 60 * 60) // interval + 2):
            if _is_legal_scheduled_slot(job, slot) and not _has_run_for_slot(job, slot):
                return slot
            slot += timedelta(seconds=interval)
        return None

    overdue_slot = _latest_cron_slot(job, current)
    if overdue_slot is not None and not _has_run_for_slot(job, overdue_slot):
        return overdue_slot
    cursor = current.replace(second=0)
    if cursor < current:
        cursor += timedelta(minutes=1)
    for _ in range(8 * 24 * 60):
        if _cron_matches(job, cursor) and not _has_run_for_slot(job, cursor):
            return cursor
        cursor += timedelta(minutes=1)
    return None


def set_job_enabled(name: str, enabled: bool) -> bool:
    with _state.lock:
        job = _state.jobs.get(name)
        if job is None:
            return False
        job.enabled = enabled
    logger.info("scheduler %s job=%s", "enabled" if enabled else "disabled", name)
    return True


def _payload_text(result_payload: Any) -> str:
    try:
        payload = json.dumps(result_payload if result_payload is not None else {}, ensure_ascii=False, default=str)
    except Exception:
        payload = json.dumps({"raw": str(result_payload)[:JOB_RUN_PAYLOAD_MAX_BYTES]}, ensure_ascii=False)
    if len(payload.encode("utf-8")) > JOB_RUN_PAYLOAD_MAX_BYTES:
        payload = json.dumps(
            {"truncated": True, "preview": payload[: JOB_RUN_PAYLOAD_MAX_BYTES - 300]},
            ensure_ascii=False,
        )
    return payload


def _record_run(
    *,
    job_name: str,
    triggered_by: str,
    status: str,
    started_at: datetime,
    finished_at: datetime | None,
    attempt_count: int,
    result_payload: Any,
    error_message: str | None,
) -> dict[str, Any] | None:
    latency_ms = int((finished_at - started_at).total_seconds() * 1000) if finished_at else None
    with session_scope() as session:
        row = session.execute(
            text(
                """
                INSERT INTO job_runs (
                    job_name, triggered_by, status, started_at, finished_at,
                    latency_ms, attempt_count, result_payload, error_message,
                    scheduled_slot, owner_id, claim_token
                ) VALUES (
                    :job_name, :triggered_by, :status, :started_at, :finished_at,
                    :latency_ms, :attempt_count, CAST(:result_payload AS jsonb), :error_message,
                    NULL, NULL, NULL
                )
                RETURNING *
                """
            ),
            {
                "job_name": job_name,
                "triggered_by": triggered_by,
                "status": status,
                "started_at": started_at,
                "finished_at": finished_at,
                "latency_ms": latency_ms,
                "attempt_count": int(attempt_count),
                "result_payload": _payload_text(result_payload),
                "error_message": error_message,
            },
        ).mappings().one_or_none()
    return dict(row) if row else None


def _run_handler(
    job: JobDefinition,
    *,
    scheduled_slot: datetime | None = None,
) -> tuple[bool, Any, str | None, int]:
    last_error: str | None = None
    last_result: Any = None
    attempts = 0
    for attempt in range(job.max_retries + 1):
        attempts = attempt + 1
        try:
            handler_args = dict(job.args)
            if scheduled_slot is not None:
                handler_args[SCHEDULED_SLOT_ARG] = scheduled_slot
            last_result = job.handler(handler_args)
            return True, last_result, None, attempts
        except Exception as exc:  # noqa: BLE001
            logger.exception("job=%s attempt=%s failed", job.name, attempts)
            last_error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[:1000]}"[:2000]
            if attempt < job.max_retries:
                time.sleep(min(2**attempt, 8))
    return False, last_result, last_error, attempts


def _execute_job(job: JobDefinition, triggered_by: str) -> dict[str, Any]:
    """Manual compatibility path; each invocation inserts an independent row."""
    started = datetime.now()
    ok, result, error, attempts = _run_handler(job)
    finished = datetime.now()
    log = _record_run(
        job_name=job.name,
        triggered_by=triggered_by,
        status="OK" if ok else "FAILED",
        started_at=started,
        finished_at=finished,
        attempt_count=attempts,
        result_payload=result,
        error_message=error,
    )
    job.last_run_at = finished
    response = {"job": job.name, "ok": ok, "log_id": (log or {}).get("id"), "attempt_count": attempts}
    response["result" if ok else "error"] = result if ok else error
    return response


def trigger_job(name: str) -> dict[str, Any]:
    with _state.lock:
        job = _state.jobs.get(name)
    if job is None:
        raise ValueError(f"job {name} not registered")
    return _execute_job(job, triggered_by="manual")


def list_job_runs(limit: int = 50, job_name: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    where: list[str] = []
    params: dict[str, Any] = {"limit": int(limit)}
    if job_name:
        where.append("job_name = :job_name")
        params["job_name"] = job_name
    if status:
        where.append("status = :status")
        params["status"] = status
    sql = "SELECT * FROM job_runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT :limit"
    with session_scope() as session:
        rows = session.execute(text(sql), params).mappings().all()
    return [dict(row) for row in rows]


def _interval_slot(job: JobDefinition, now: datetime) -> datetime:
    interval = max(int(job.interval_seconds or 1), 1)
    slot_epoch = int(now.timestamp()) // interval * interval
    return datetime.fromtimestamp(slot_epoch, tz=now.tzinfo)


def _scheduled_slot(job: JobDefinition, now: datetime) -> datetime | None:
    if job.interval_seconds is not None:
        slot = _interval_slot(job, now)
        return slot if _is_legal_scheduled_slot(job, slot) else None
    return _latest_cron_slot(job, now)


def _is_due(job: JobDefinition, now: datetime) -> bool:
    if not job.enabled:
        return False
    slot = _scheduled_slot(job, now)
    return slot is not None and not _has_run_for_slot(job, slot)


def _latest_cron_slot(job: JobDefinition, now: datetime) -> datetime | None:
    """Return the single latest legal cron minute at or before ``now``.

    Eight days covers the longest gap produced by the supported weekly
    weekday schedule while preserving ``now``'s naive/aware timezone form.
    """
    cursor = now.replace(second=0, microsecond=0)
    for _ in range(8 * 24 * 60):
        if _cron_matches(job, cursor):
            return cursor
        cursor -= timedelta(minutes=1)
    return None


def _cron_matches(job: JobDefinition, candidate: datetime) -> bool:
    local = _as_shanghai(candidate)
    if job.cron_hour is not None and job.cron_hour != local.hour:
        return False
    if job.cron_minute is not None and job.cron_minute != local.minute:
        return False
    return _automatic_slot_allowed(job, candidate)


def _as_shanghai(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=SHANGHAI_TZ)
    return value.astimezone(SHANGHAI_TZ)


def _inside_active_window(job: JobDefinition, candidate: datetime) -> bool:
    if not job.active_time_windows:
        return True
    current_time = _as_shanghai(candidate).time().replace(tzinfo=None)
    return any(
        start <= current_time <= end if start <= end else current_time >= start or current_time <= end
        for start, end in job.active_time_windows
    )


def _automatic_slot_allowed(job: JobDefinition, candidate: datetime) -> bool:
    local = _as_shanghai(candidate)
    if job.cron_weekdays is not None and local.weekday() not in job.cron_weekdays:
        return False
    if not _inside_active_window(job, candidate):
        return False
    if job.skip_holidays and not _sse_trade_day(local.date()):
        return False
    return True


def _is_legal_scheduled_slot(job: JobDefinition, candidate: datetime) -> bool:
    if job.interval_seconds is not None:
        interval = max(int(job.interval_seconds), 1)
        if candidate.microsecond != 0 or int(candidate.timestamp()) % interval != 0:
            return False
        return _automatic_slot_allowed(job, candidate)
    return _cron_matches(job, candidate)


def _has_run_for_slot(job: JobDefinition, slot: datetime) -> bool:
    return (
        job.last_scheduled_slot is not None
        and int(job.last_scheduled_slot.timestamp()) >= int(slot.timestamp())
    )


def _hydrate_recent_runs(jobs: list[JobDefinition]) -> None:
    """One query for every registered job; never an N+1 restart scan."""
    names = sorted({job.name for job in jobs})
    if not names:
        return
    with session_scope() as session:
        rows = session.execute(
            text(
                """
                SELECT
                    job_name,
                    MAX(finished_at)
                        FILTER (WHERE status <> 'RUNNING') AS last_run_at,
                    MAX(COALESCE(scheduled_slot, started_at))
                        FILTER (
                            WHERE triggered_by = 'cron'
                              AND status <> 'RUNNING'
                        ) AS last_scheduled_slot,
                    MAX(scheduled_slot)
                        FILTER (
                            WHERE triggered_by = 'cron'
                              AND status = 'RUNNING'
                        ) AS running_slot
                FROM job_runs
                WHERE job_name = ANY(CAST(:job_names AS varchar[]))
                GROUP BY job_name
                """
            ),
            {"job_names": names},
        ).mappings().all()
    latest = {str(row["job_name"]): row["last_run_at"] for row in rows}
    latest_slots = {str(row["job_name"]): row["last_scheduled_slot"] for row in rows}
    _state.takeover_slots = {
        str(row["job_name"]): row["running_slot"]
        for row in rows
        if row.get("running_slot") is not None
    }
    for job in jobs:
        if latest.get(job.name) is not None:
            job.last_run_at = latest[job.name]
        if latest_slots.get(job.name) is not None:
            job.last_scheduled_slot = latest_slots[job.name]


def _discard_connection(connection: Any) -> None:
    try:
        connection.invalidate()
    finally:
        connection.close()


def _release_owner_connection(*, invalidate: bool = False) -> None:
    connection = _state.owner_connection
    _state.owner_connection = None
    _state.owner_since = None
    _state.owner_hydrated = False
    _state.takeover_slots = {}
    if connection is None:
        return
    if invalidate:
        _discard_connection(connection)
        return
    try:
        unlocked = bool(
            connection.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": SCHEDULER_ADVISORY_LOCK_ID},
            ).scalar_one()
        )
        connection.commit()
        if not unlocked:
            raise RuntimeError("scheduler advisory lock was not held during unlock")
        connection.close()
    except Exception:  # noqa: BLE001
        logger.exception("scheduler owner unlock failed; invalidating physical connection")
        _discard_connection(connection)


def _owner_connection_alive() -> bool:
    connection = _state.owner_connection
    if connection is None:
        return False
    try:
        connection.execute(text("SELECT 1"))
        connection.commit()
        return True
    except Exception:  # noqa: BLE001
        logger.exception("scheduler owner connection lost")
        _release_owner_connection(invalidate=True)
        return False


def _try_acquire_owner(jobs: list[JobDefinition]) -> bool:
    connection = get_engine().connect()
    try:
        acquired = bool(
            connection.execute(
                text("SELECT pg_try_advisory_lock(:lock_id)"),
                {"lock_id": SCHEDULER_ADVISORY_LOCK_ID},
            ).scalar_one()
        )
        connection.commit()
        if not acquired:
            connection.close()
            return False
        _state.owner_connection = connection
        _state.owner_since = datetime.now()
        _hydrate_recent_runs(jobs)
        _state.owner_hydrated = True
        logger.info("scheduler owner acquired owner_id=%s", _state.owner_id)
        return True
    except Exception:  # noqa: BLE001
        logger.exception("scheduler owner acquisition/hydration failed")
        if _state.owner_connection is connection:
            _release_owner_connection()
        else:
            _discard_connection(connection)
        return False


def _ensure_owner(jobs: list[JobDefinition]) -> bool:
    if _state.owner_connection is not None:
        return _owner_connection_alive()
    return _try_acquire_owner(jobs)


def _claim_scheduled_run(
    job: JobDefinition,
    slot: datetime,
    now: datetime,
    *,
    takeover: bool = False,
) -> dict[str, Any] | None:
    connection = _state.owner_connection
    # A hydrated RUNNING row must be fenced before any fallible calendar or
    # active-window validation.  Fresh claims still validate before INSERT.
    if connection is None or (not takeover and not _is_legal_scheduled_slot(job, slot)):
        return None
    claim_token = uuid.uuid4().hex
    params = {
        "job_name": job.name,
        "scheduled_slot": slot,
        "owner_id": _state.owner_id,
        "claim_token": claim_token,
        "started_at": now,
        "allow_same_owner_takeover": bool(takeover),
    }
    try:
        row = connection.execute(
            text(
                """
                INSERT INTO job_runs (
                    job_name, triggered_by, status, started_at, attempt_count,
                    result_payload, scheduled_slot, owner_id, claim_token
                ) VALUES (
                    :job_name, 'cron', 'RUNNING', :started_at, 1,
                    '{}'::jsonb, :scheduled_slot, :owner_id, :claim_token
                )
                ON CONFLICT (job_name, scheduled_slot)
                    WHERE triggered_by = 'cron' AND scheduled_slot IS NOT NULL
                DO NOTHING
                RETURNING *
                """
            ),
            params,
        ).mappings().one_or_none()
        if row is None:
            row = connection.execute(
                text(
                    """
                    UPDATE job_runs
                    SET owner_id = :owner_id,
                        claim_token = :claim_token,
                        started_at = :started_at,
                        finished_at = NULL,
                        latency_ms = NULL,
                        result_payload = '{}'::jsonb,
                        error_message = NULL,
                        attempt_count = attempt_count + 1
                    WHERE job_name = :job_name
                      AND scheduled_slot = :scheduled_slot
                      AND triggered_by = 'cron'
                      AND status = 'RUNNING'
                      AND (
                          owner_id IS DISTINCT FROM :owner_id
                          OR :allow_same_owner_takeover
                      )
                    RETURNING *
                    """
                ),
                params,
            ).mappings().one_or_none()
        # The dedicated owner connection may run this short claim transaction,
        # but it is always committed before the handler starts.
        connection.commit()
        return dict(row) if row else None
    except Exception:
        try:
            connection.rollback()
        finally:
            if _state.owner_connection is connection:
                _release_owner_connection(invalidate=True)
        raise


def _finish_claimed_run(
    claim: dict[str, Any],
    *,
    status: str,
    finished_at: datetime,
    attempt_count: int,
    result_payload: Any,
    error_message: str | None,
) -> dict[str, Any] | None:
    started_at = claim.get("started_at") or finished_at
    latency_ms = int((finished_at.timestamp() - started_at.timestamp()) * 1000)
    with session_scope() as session:
        row = session.execute(
            text(
                """
                UPDATE job_runs
                SET status = :status,
                    finished_at = :finished_at,
                    latency_ms = :latency_ms,
                    attempt_count = :attempt_count,
                    result_payload = CAST(:result_payload AS jsonb),
                    error_message = :error_message
                WHERE id = :id
                  AND claim_token = :claim_token
                  AND status = 'RUNNING'
                RETURNING *
                """
            ),
            {
                "id": claim["id"],
                "claim_token": claim["claim_token"],
                "status": status,
                "finished_at": finished_at,
                "latency_ms": latency_ms,
                "attempt_count": int(attempt_count),
                "result_payload": _payload_text(result_payload),
                "error_message": error_message,
            },
        ).mappings().one_or_none()
    return dict(row) if row else None


def _execute_claimed_job(job: JobDefinition, claim: dict[str, Any]) -> dict[str, Any]:
    ok, result, error, local_attempts = _run_handler(
        job,
        scheduled_slot=claim["scheduled_slot"],
    )
    attempts = int(claim.get("attempt_count") or 1) + local_attempts - 1
    finished = datetime.now()
    log = _finish_claimed_run(
        claim,
        status="OK" if ok else "FAILED",
        finished_at=finished,
        attempt_count=attempts,
        result_payload=result,
        error_message=error,
    )
    if log is not None:
        job.last_run_at = finished
        job.last_scheduled_slot = claim["scheduled_slot"]
    response = {"job": job.name, "ok": ok, "log_id": (log or {}).get("id"), "attempt_count": attempts}
    response["result" if ok else "error"] = result if ok else error
    return response


def _skip_misfire(
    job: JobDefinition,
    claim: dict[str, Any],
    now: datetime,
    *,
    reason: str = "misfire_grace_exceeded",
) -> None:
    log = _finish_claimed_run(
        claim,
        status="SKIPPED",
        finished_at=now,
        attempt_count=int(claim.get("attempt_count") or 1),
        result_payload={"reason": reason},
        error_message=None,
    )
    if log is not None:
        job.last_run_at = now
        job.last_scheduled_slot = claim["scheduled_slot"]


def _run_due_jobs_with_advisory_lock(jobs: list[JobDefinition], now: datetime) -> bool:
    """Compatibility facade: the advisory lock is now a session owner lock."""
    if not _ensure_owner(jobs):
        return False
    for job in jobs:
        try:
            takeover_slot = _state.takeover_slots.get(job.name)
            slot = takeover_slot or _scheduled_slot(job, now)
            if (
                (takeover_slot is None and not job.enabled)
                or slot is None
                or (takeover_slot is None and _has_run_for_slot(job, slot))
            ):
                continue
            # A connection lost during a long handler must fence this old process
            # before it can claim another slot under a successor's ownership.
            if not _owner_connection_alive():
                return False
            if takeover_slot is None:
                claim = _claim_scheduled_run(job, slot, now)
            else:
                claim = _claim_scheduled_run(job, slot, now, takeover=True)
            if claim is None:
                _state.takeover_slots.pop(job.name, None)
                job.last_scheduled_slot = slot
                continue
            # PostgreSQL TIMESTAMPTZ hydration is aware while the scheduler's
            # local wall clock is naive. Epoch arithmetic gives both the same
            # comparison basis and avoids mixed-datetime subtraction errors.
            slot_age_seconds = now.timestamp() - slot.timestamp()
            if not _is_legal_scheduled_slot(job, slot):
                _skip_misfire(job, claim, now, reason="invalid_scheduled_slot")
            elif slot_age_seconds > max(int(job.misfire_grace_seconds), 0):
                _skip_misfire(job, claim, now)
            else:
                logger.info("scheduler trigger job=%s slot=%s", job.name, slot.isoformat())
                _execute_claimed_job(job, claim)
            _state.takeover_slots.pop(job.name, None)
        except Exception:  # noqa: BLE001
            logger.exception("scheduler unexpected loop error job=%s", job.name)
    return True


def _scheduler_loop() -> None:
    logger.info("scheduler loop started owner_id=%s", _state.owner_id)
    try:
        while not _state.stop_event.is_set():
            now = _shanghai_now_naive()
            with _state.lock:
                jobs = list(_state.jobs.values())
            try:
                if not _run_due_jobs_with_advisory_lock(jobs, now):
                    logger.debug("scheduler contender waiting for owner lock")
            except Exception:  # noqa: BLE001
                logger.exception("scheduler owner loop error")
            _state.stop_event.wait(SCHEDULER_OWNER_RETRY_SECONDS)
    finally:
        _release_owner_connection()
        logger.info("scheduler loop stopped owner_id=%s", _state.owner_id)


def start_scheduler() -> dict[str, Any]:
    with _state.lock:
        if _state.thread and _state.thread.is_alive():
            return {"running": True, "jobs": [job.name for job in _state.jobs.values()]}
        _state.stop_event.clear()
        _state.thread = threading.Thread(target=_scheduler_loop, name="a-stock-scheduler", daemon=True)
        _state.thread.start()
        jobs = [job.name for job in _state.jobs.values()]
    return {"running": True, "jobs": jobs}


def stop_scheduler() -> dict[str, Any]:
    _state.stop_event.set()
    with _state.lock:
        thread = _state.thread
    if thread and thread is not threading.current_thread():
        thread.join(timeout=10)
    with _state.lock:
        if _state.thread is thread and (thread is None or not thread.is_alive()):
            _state.thread = None
    if thread is None or not thread.is_alive():
        _release_owner_connection()
    return {"running": False}


def is_running() -> bool:
    with _state.lock:
        return bool(_state.thread and _state.thread.is_alive())


def scheduler_status() -> dict[str, Any]:
    return {
        "running": is_running(),
        "jobs": list_jobs(),
        "advisory_lock": {
            "backend": "postgresql",
            "lock_id": SCHEDULER_ADVISORY_LOCK_ID,
            "mode": "pg_try_advisory_lock",
            "role": "owner" if _state.owner_connection is not None else "contender",
            "owner_id": _state.owner_id,
            "owner_since": _state.owner_since.isoformat() if _state.owner_since else None,
            "hydrated": _state.owner_hydrated,
        },
    }
