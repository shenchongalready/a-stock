from __future__ import annotations

import json
import secrets
from typing import Any

from src.config import task_reliability_config
from src.infrastructure.postgres import fetch_all, fetch_one_returning
from src.infrastructure.task_execution_context import (
    bind_task_execution_lease,
    clear_task_execution_lease,
    current_task_execution_token,
    is_managed_task_claim,
    task_execution_lease_lost,
)
from src.services.data_sync.task_concurrency_service import release_task_flight_from_payload
from src.services.data_sync.task_error_service import (
    sanitize_task_error_summary,
    sanitize_task_result_for_public,
)
from src.services.data_sync.task_run_creation_service import (
    TASK_LIST_REDIS_TTL_SECONDS,
    TaskRunRecord,
    create_task_run,
    get_active_task_run_by_concurrency_key,
    get_task_run,
    get_task_run_by_idempotency_key,
    list_task_runs,
    task_run_reuse_reason,
    task_run_should_dispatch,
)


TASK_STATUS_QUEUED = "queued"
TASK_STATUS_RUNNING = "running"
TASK_STATUS_SUCCEEDED = "succeeded"
TASK_STATUS_FAILED = "failed"
TASK_STATUS_CANCELLED = "cancelled"
_PUBLIC_INTERNAL_FIELDS = frozenset({"execution_token", "worker_id", "lease_expires_at", "run_generation"})


def project_public_task_run(task: dict[str, Any]) -> dict[str, Any]:
    """Copy an internal task row into its public HTTP representation."""

    public_task = dict(task)
    public_task["payload"] = None
    if "result" in task and str(task.get("status") or "").strip().lower() in {
        TASK_STATUS_FAILED,
        TASK_STATUS_CANCELLED,
    }:
        public_task["result"] = sanitize_task_result_for_public(task.get("result"))
    for field in _PUBLIC_INTERNAL_FIELDS:
        public_task.pop(field, None)
    return public_task


def _jsonb(value: dict[str, Any] | None) -> str:
    return json.dumps(value or {}, ensure_ascii=False, default=str)


def mark_task_running(
    task_id: int,
    *,
    stage: str = "running",
    worker_id: str | None = None,
    execution_token: str | None = None,
    lease_seconds: int | None = None,
) -> dict[str, Any] | None:
    claimed_token = str(execution_token or secrets.token_hex(32))
    resolved_worker_id = str(worker_id or task_reliability_config.worker_id("inline"))[:160]
    resolved_lease_seconds = max(int(lease_seconds or task_reliability_config.TASK_RUN_LEASE_SECONDS), 1)
    managed_claim = is_managed_task_claim()
    row = fetch_one_returning(
        """
        UPDATE task_runs
        SET status = :status,
            current_stage = :stage,
            error_code = NULL, error_summary = NULL,
            started_at = COALESCE(started_at, now()),
            deadline_at = CASE
                WHEN timeout_seconds IS NULL THEN NULL
                ELSE now() + (timeout_seconds * INTERVAL '1 second')
            END,
            last_heartbeat_at = now(),
            execution_token = :execution_token,
            worker_id = :worker_id,
            lease_expires_at = now() + (
                CASE
                    WHEN :managed_claim THEN :lease_seconds
                    ELSE GREATEST(:lease_seconds, COALESCE(timeout_seconds, :lease_seconds))
                END * INTERVAL '1 second'
            ),
            run_generation = run_generation + 1,
            updated_at = now()
        WHERE id = :task_id AND status = 'queued'
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "status": TASK_STATUS_RUNNING,
            "stage": stage,
            "execution_token": claimed_token,
            "worker_id": resolved_worker_id,
            "lease_seconds": resolved_lease_seconds,
            "managed_claim": managed_claim,
        },
    )
    if row is not None and not managed_claim:
        bind_task_execution_lease(task_id=int(task_id), execution_token=claimed_token)
    return row


def renew_task_lease(
    task_id: int,
    *,
    execution_token: str,
    lease_seconds: int | None = None,
) -> dict[str, Any] | None:
    if _execution_write_is_blocked():
        return None
    return fetch_one_returning(
        """
        UPDATE task_runs
        SET last_heartbeat_at = now(),
            lease_expires_at = now() + (:lease_seconds * INTERVAL '1 second'),
            updated_at = now()
        WHERE id = :task_id
          AND status = 'running'
          AND execution_token = :execution_token
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "execution_token": str(execution_token),
            "lease_seconds": max(int(lease_seconds or task_reliability_config.TASK_RUN_LEASE_SECONDS), 1),
        },
    )


def update_task_progress(
    task_id: int,
    *,
    stage: str | None = None,
    progress_current: int | None = None,
    progress_total: int | None = None,
    execution_token: str | None = None,
) -> dict[str, Any] | None:
    if _execution_write_is_blocked():
        return None
    resolved_token = _resolved_execution_token(task_id, execution_token)
    if resolved_token is None:
        return None

    return fetch_one_returning(
        """
        UPDATE task_runs
        SET current_stage = COALESCE(:stage, current_stage),
            progress_current = COALESCE(:progress_current, progress_current),
            progress_total = COALESCE(:progress_total, progress_total),
            last_heartbeat_at = now(),
            updated_at = now()
        WHERE id = :task_id
          AND status = 'running'
          AND execution_token = :execution_token
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "stage": stage,
            "progress_current": progress_current,
            "progress_total": progress_total,
            "execution_token": resolved_token,
        },
    )


def update_factor_snapshot_checkpoint(
    task_id: int,
    *,
    checkpoint: dict[str, Any],
    execution_token: str | None = None,
) -> dict[str, Any] | None:
    """Persist a fenced, restartable checkpoint without publishing success."""

    if _execution_write_is_blocked():
        return None
    resolved_token = _resolved_execution_token(task_id, execution_token)
    if resolved_token is None:
        return None
    return fetch_one_returning(
        """
        UPDATE task_runs
        SET result = jsonb_set(
                COALESCE(result, '{}'::jsonb),
                '{factor_snapshot_checkpoint}',
                CAST(:checkpoint AS jsonb),
                true
            ),
            last_heartbeat_at = now(),
            updated_at = now()
        WHERE id = :task_id
          AND status = 'running'
          AND execution_token = :execution_token
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "checkpoint": _jsonb(checkpoint),
            "execution_token": resolved_token,
        },
    )


def request_task_cancellation(task_id: int) -> dict[str, Any] | None:
    return fetch_one_returning(
        """
        UPDATE task_runs
        SET cancellation_requested = true,
            updated_at = now()
        WHERE id = :task_id AND status IN ('queued', 'running')
        RETURNING *
        """,
        {"task_id": int(task_id)},
    )


def is_task_cancellation_requested(task_id: int) -> bool:
    row = get_task_run(task_id)
    return bool(row and row.get("cancellation_requested"))


def mark_task_cancelled(
    task_id: int,
    *,
    result: dict[str, Any] | None = None,
    execution_token: str | None = None,
) -> dict[str, Any] | None:
    if _execution_write_is_blocked():
        return None
    resolved_token = _resolved_execution_token(task_id, execution_token)
    predicate = _terminal_predicate(resolved_token, allow_queued=True)
    row = fetch_one_returning(
        f"""
        UPDATE task_runs
        SET status = :status,
            result = CAST(:result AS jsonb),
            current_stage = 'cancelled',
            lease_expires_at = NULL,
            finished_at = COALESCE(finished_at, now()),
            updated_at = now()
        WHERE id = :task_id AND {predicate}
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "status": TASK_STATUS_CANCELLED,
            "result": _jsonb(result),
            "execution_token": resolved_token,
        },
    )
    _release_terminal_flight(row)
    _clear_execution_context_for_row(task_id, row)
    return row


def mark_task_succeeded(
    task_id: int,
    *,
    result: dict[str, Any] | None = None,
    execution_token: str | None = None,
) -> dict[str, Any] | None:
    if _execution_write_is_blocked():
        return None
    resolved_token = _resolved_execution_token(task_id, execution_token)
    if resolved_token is None:
        return None
    row = fetch_one_returning(
        """
        UPDATE task_runs
        SET status = :status,
            progress_current = COALESCE(progress_total, progress_current),
            result = CAST(:result AS jsonb),
            current_stage = 'done',
            error_code = NULL, error_summary = NULL,
            lease_expires_at = NULL,
            finished_at = COALESCE(finished_at, now()),
            updated_at = now()
        WHERE id = :task_id
          AND status = 'running'
          AND execution_token = :execution_token
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "status": TASK_STATUS_SUCCEEDED,
            "result": _jsonb(result),
            "execution_token": resolved_token,
        },
    )
    _release_terminal_flight(row)
    _clear_execution_context_for_row(task_id, row)
    return row


def mark_task_failed(
    task_id: int,
    *,
    error_code: str,
    error_summary: str,
    result: dict[str, Any] | None = None,
    execution_token: str | None = None,
    allow_queued: bool = True,
    queued_only: bool = False,
) -> dict[str, Any] | None:
    if _execution_write_is_blocked():
        return None
    public_error_summary = sanitize_task_error_summary(error_code, error_summary)
    resolved_token = _resolved_execution_token(task_id, execution_token)
    predicate = (
        "status = 'queued' AND execution_token IS NULL"
        if queued_only
        else _terminal_predicate(resolved_token, allow_queued=allow_queued)
    )
    if predicate == "false":
        return None
    row = fetch_one_returning(
        f"""
        UPDATE task_runs
        SET status = :status,
            error_code = :error_code,
            error_summary = :error_summary,
            result = CAST(:result AS jsonb),
            current_stage = 'failed',
            lease_expires_at = NULL,
            finished_at = COALESCE(finished_at, now()),
            updated_at = now()
        WHERE id = :task_id AND {predicate}
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "status": TASK_STATUS_FAILED,
            "error_code": error_code,
            "error_summary": public_error_summary,
            "result": _jsonb(result),
            "execution_token": resolved_token,
        },
    )
    _release_terminal_flight(row)
    _clear_execution_context_for_row(task_id, row)
    return row


def mark_task_retry_queued(
    task_id: int,
    *,
    error_code: str,
    error_summary: str,
    result: dict[str, Any] | None = None,
    execution_token: str | None = None,
) -> dict[str, Any] | None:
    if _execution_write_is_blocked():
        return None
    public_error_summary = sanitize_task_error_summary(error_code, error_summary)
    resolved_token = _resolved_execution_token(task_id, execution_token)
    if resolved_token is None:
        return None
    row = fetch_one_returning(
        """
        UPDATE task_runs
        SET status = :status,
            retry_count = retry_count + 1,
            current_stage = 'retry queued',
            error_code = :error_code,
            error_summary = :error_summary,
            result = CAST(:result AS jsonb),
            scheduled_at = now() + (retry_delay_seconds * INTERVAL '1 second'),
            deadline_at = NULL,
            last_heartbeat_at = NULL,
            execution_token = NULL,
            worker_id = NULL,
            lease_expires_at = NULL,
            updated_at = now()
        WHERE id = :task_id
          AND status = 'running'
          AND execution_token = :execution_token
          AND retry_count < max_retries
          AND cancellation_requested = false
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "status": TASK_STATUS_QUEUED,
            "error_code": error_code[:80],
            "error_summary": public_error_summary,
            "result": _jsonb(result),
            "execution_token": resolved_token,
        },
    )
    _clear_execution_context_for_row(task_id, row)
    return row


def reclaim_expired_task_runs(*, heartbeat_stale_minutes: int = 30, limit: int = 100) -> dict[str, Any]:
    """Single-claim expired executions and fence the abandoned generation.

    The NULL-lease branch is only for rows running before migration 106. New
    executions are reclaimed strictly by lease expiry, so a live renewed lease
    is never overridden merely because its original deadline is old.
    """

    rows = fetch_all(
        """
        WITH stale AS (
            SELECT id
            FROM task_runs
            WHERE status = 'running'
              AND (
                (deadline_at IS NOT NULL AND deadline_at < now())
                OR lease_expires_at < now()
                OR (
                    lease_expires_at IS NULL
                    AND last_heartbeat_at IS NOT NULL
                    AND last_heartbeat_at < now() - (:heartbeat_stale_minutes * INTERVAL '1 minute')
                )
              )
            ORDER BY lease_expires_at ASC NULLS FIRST, id ASC
            FOR UPDATE SKIP LOCKED
            LIMIT :limit
        )
        UPDATE task_runs t
        SET status = CASE WHEN t.retry_count < t.max_retries THEN 'queued' ELSE 'failed' END,
            retry_count = CASE
                WHEN t.retry_count < t.max_retries THEN t.retry_count + 1
                ELSE t.retry_count
            END,
            current_stage = CASE
                WHEN t.retry_count < t.max_retries THEN 'expired lease retry queued'
                ELSE 'failed'
            END,
            error_code = CASE
                WHEN t.retry_count < t.max_retries THEN 'TASK_LEASE_EXPIRED_REQUEUED'
                ELSE 'TASK_LEASE_EXPIRED_FAILED'
            END,
            error_summary = CASE
                WHEN t.retry_count < t.max_retries THEN 'task execution lease expired and was queued for retry'
                ELSE 'task execution lease expired after retry budget was exhausted'
            END,
            scheduled_at = CASE WHEN t.retry_count < t.max_retries THEN now() ELSE t.scheduled_at END,
            deadline_at = NULL,
            last_heartbeat_at = NULL,
            execution_token = NULL,
            worker_id = NULL,
            lease_expires_at = NULL,
            finished_at = CASE
                WHEN t.retry_count < t.max_retries THEN t.finished_at
                ELSE COALESCE(t.finished_at, now())
            END,
            updated_at = now()
        FROM stale
        WHERE t.id = stale.id AND t.status = 'running'
        RETURNING t.*
        """,
        {"heartbeat_stale_minutes": max(int(heartbeat_stale_minutes), 1), "limit": max(int(limit), 1)},
    )
    requeued = [row for row in rows if row.get("status") == TASK_STATUS_QUEUED]
    failed = [row for row in rows if row.get("status") == TASK_STATUS_FAILED]
    for row in failed:
        _release_terminal_flight(row)
    return {"requeued": requeued, "failed": failed}


def reclaim_stale_task_runs(*, heartbeat_stale_minutes: int = 30, limit: int = 100) -> dict[str, int]:
    reclaimed = reclaim_expired_task_runs(heartbeat_stale_minutes=heartbeat_stale_minutes, limit=limit)
    return {"requeued": len(reclaimed["requeued"]), "failed": len(reclaimed["failed"])}


def reclaim_stale_queued_task_runs(*, stale_minutes: int = 5, limit: int = 100) -> list[dict[str, Any]]:
    return fetch_all(
        """
        WITH stale AS (
            SELECT id
            FROM task_runs
            WHERE status = 'queued'
              AND scheduled_at < now() - (:stale_minutes * INTERVAL '1 minute')
            ORDER BY scheduled_at ASC, id ASC
            FOR UPDATE SKIP LOCKED
            LIMIT :limit
        )
        UPDATE task_runs t
        SET current_stage = 'queued reaper redispatch',
            error_code = 'STALE_QUEUED_REDISPATCH',
            error_summary = 'queued task redispatched after broker delivery timeout',
            scheduled_at = now(),
            updated_at = now()
        FROM stale
        WHERE t.id = stale.id
        RETURNING t.*
        """,
        {"stale_minutes": max(int(stale_minutes), 1), "limit": max(int(limit), 1)},
    )


def _release_terminal_flight(row: dict[str, Any] | None) -> None:
    if row is not None:
        release_task_flight_from_payload(row.get("payload"))


def _execution_write_is_blocked() -> bool:
    """Fail closed locally once this execution's renewal context loses its lease."""

    return task_execution_lease_lost()


def _resolved_execution_token(task_id: int, explicit: str | None) -> str | None:
    if explicit:
        return str(explicit)
    return current_task_execution_token(int(task_id))


def _terminal_predicate(execution_token: str | None, *, allow_queued: bool) -> str:
    if execution_token:
        return "status = 'running' AND execution_token = :execution_token"
    if allow_queued:
        return "status = 'queued' AND execution_token IS NULL"
    return "false"


def _clear_execution_context_for_row(task_id: int, row: dict[str, Any] | None) -> None:
    if row is not None:
        clear_task_execution_lease(int(task_id))
