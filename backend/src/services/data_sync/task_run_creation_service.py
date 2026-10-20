from __future__ import annotations

import json
from typing import Any

from sqlalchemy.exc import IntegrityError

from src.infrastructure.cache import cache_key, get_or_set_json
from src.infrastructure.postgres import fetch_all, fetch_one, fetch_one_returning
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.services.data_sync.task_concurrency_service import (
    TASK_FLIGHT_PAYLOAD_KEY,
    acquire_task_flight,
    canonical_task_fingerprint,
    existing_task_matches_fingerprint,
    _optional_int,
    release_task_flight,
)
from src.services.data_sync.task_execution_policy import ConcurrencyKeyContext, get_task_execution_policy
from src.services.data_sync.task_outcome_service import is_never_dispatched_failure, reset_never_dispatched_failure


TASK_STATUS_QUEUED = "queued"
TASK_STATUS_RUNNING = "running"
TASK_LIST_REDIS_TTL_SECONDS = 5


class TaskRunRecord(dict[str, Any]):
    """Task row plus non-serialized creation metadata used by dispatch callers."""

    def __init__(self, row: dict[str, Any], *, created: bool, reuse_reason: str | None = None) -> None:
        super().__init__(row)
        self.created = bool(created)
        self.reuse_reason = reuse_reason


def task_run_should_dispatch(task: dict[str, Any]) -> bool:
    created = task.created if isinstance(task, TaskRunRecord) else True
    return created and task.get("status") == TASK_STATUS_QUEUED


def task_run_reuse_reason(task: dict[str, Any]) -> str | None:
    return task.reuse_reason if isinstance(task, TaskRunRecord) else None


def create_task_run(
    *,
    task_type: str,
    payload: dict[str, Any] | None = None,
    queue_name: str | None = None,
    idempotency_key: str | None = None,
    created_by_user_id: int | None = None,
    account_id: int | None = None,
    priority: int = 0,
    max_retries: int = 0,
    retry_delay_seconds: int = 30,
    timeout_seconds: int | None = None,
) -> dict[str, Any]:
    task_type = str(task_type or "").strip()
    task_payload = dict(payload or {})
    policy = get_task_execution_policy(task_type)
    resolved_queue_name = str(queue_name or policy.queue_name)
    concurrency_key = policy.concurrency_key(
        ConcurrencyKeyContext(
            task_type=task_type,
            payload=task_payload,
            created_by_user_id=created_by_user_id,
            account_id=account_id,
            idempotency_key=idempotency_key,
        )
    )
    canonical_fingerprint = canonical_task_fingerprint(
        task_type=task_type,
        payload=task_payload,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
    )

    if idempotency_key:
        existing = get_task_run_by_idempotency_key(idempotency_key)
        if existing is not None:
            recovered = _recover_never_dispatched_task(
                existing,
                idempotency_key=idempotency_key,
                task_type=task_type,
                created_by_user_id=created_by_user_id,
                account_id=account_id,
                canonical_fingerprint=canonical_fingerprint,
            )
            if recovered is not None:
                return recovered
            if existing.get("status") in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING}:
                return _reuse_or_conflict(existing, canonical_fingerprint=canonical_fingerprint, task_type=task_type)
            return TaskRunRecord(existing, created=False, reuse_reason="idempotency_key")

    flight = None
    if concurrency_key:
        ttl_seconds = max(int(timeout_seconds or 24 * 60 * 60), 1) + 300
        flight = acquire_task_flight(concurrency_key, ttl_seconds=ttl_seconds)
        active = get_active_task_run_by_concurrency_key(concurrency_key)
        if active is not None:
            release_task_flight(flight)
            return _reuse_or_conflict(active, canonical_fingerprint=canonical_fingerprint, task_type=task_type)
        if flight.acquired:
            task_payload[TASK_FLIGHT_PAYLOAD_KEY] = flight.metadata(canonical_fingerprint=canonical_fingerprint)

    try:
        row = fetch_one_returning(
            """
            INSERT INTO task_runs (
                task_type, queue_name, status, priority, idempotency_key, concurrency_key,
                payload, created_by_user_id, account_id, scheduled_at,
                max_retries, retry_delay_seconds, timeout_seconds
            )
            VALUES (
                :task_type, :queue_name, :status, :priority, :idempotency_key, :concurrency_key,
                CAST(:payload AS jsonb), :created_by_user_id, :account_id, now(),
                :max_retries, :retry_delay_seconds, :timeout_seconds
            )
            RETURNING *
            """,
            {
                "task_type": task_type,
                "queue_name": resolved_queue_name,
                "status": TASK_STATUS_QUEUED,
                "priority": int(priority),
                "idempotency_key": idempotency_key,
                "concurrency_key": concurrency_key,
                "payload": _jsonb(task_payload),
                "created_by_user_id": created_by_user_id,
                "account_id": account_id,
                "max_retries": int(max_retries),
                "retry_delay_seconds": int(retry_delay_seconds),
                "timeout_seconds": int(timeout_seconds) if timeout_seconds is not None else None,
            },
        )
    except IntegrityError:
        try:
            winner = get_task_run_by_idempotency_key(idempotency_key) if idempotency_key else None
            active = get_active_task_run_by_concurrency_key(concurrency_key) if winner is None and concurrency_key else None
        finally:
            if flight is not None:
                release_task_flight(flight)
        if winner is not None:
            return _reuse_or_conflict(winner, canonical_fingerprint=canonical_fingerprint, task_type=task_type)
        if active is not None:
            return _reuse_or_conflict(active, canonical_fingerprint=canonical_fingerprint, task_type=task_type)
        raise
    return TaskRunRecord(row or {}, created=True)


def _recover_never_dispatched_task(
    existing: dict[str, Any],
    *,
    idempotency_key: str,
    task_type: str,
    created_by_user_id: int | None,
    account_id: int | None,
    canonical_fingerprint: str,
) -> TaskRunRecord | None:
    if not is_never_dispatched_failure(existing):
        return None
    if not existing_task_matches_fingerprint(existing, canonical_fingerprint):
        return None

    concurrency_key = str(existing.get("concurrency_key") or "")
    active = get_active_task_run_by_concurrency_key(concurrency_key)
    if active is not None:
        return _reuse_or_conflict(active, canonical_fingerprint=canonical_fingerprint, task_type=task_type)
    try:
        recovered = reset_never_dispatched_failure(
            task_id=int(existing["id"]),
            idempotency_key=idempotency_key,
            task_type=task_type,
            created_by_user_id=created_by_user_id,
            account_id=account_id,
            expected_payload=_jsonb(existing.get("payload")),
            compare_and_swap=fetch_one_returning,
        )
    except IntegrityError:
        active = get_active_task_run_by_concurrency_key(concurrency_key)
        if active is None:
            raise
        return _reuse_or_conflict(active, canonical_fingerprint=canonical_fingerprint, task_type=task_type)
    if recovered is not None:
        return TaskRunRecord(recovered, created=True)

    latest = get_task_run_by_idempotency_key(idempotency_key)
    if latest is None:
        return TaskRunRecord(existing, created=False, reuse_reason="idempotency_key")
    if latest.get("status") in {TASK_STATUS_QUEUED, TASK_STATUS_RUNNING}:
        return _reuse_or_conflict(
            latest,
            canonical_fingerprint=canonical_fingerprint,
            task_type=task_type,
        )
    return TaskRunRecord(latest, created=False, reuse_reason="idempotency_key")


def get_task_run(task_id: int) -> dict[str, Any] | None:
    return fetch_one("SELECT * FROM task_runs WHERE id = :task_id", {"task_id": int(task_id)})


def get_task_run_by_idempotency_key(idempotency_key: str) -> dict[str, Any] | None:
    return fetch_one(
        "SELECT * FROM task_runs WHERE idempotency_key = :idempotency_key ORDER BY id DESC LIMIT 1",
        {"idempotency_key": idempotency_key},
    )


def get_active_task_run_by_concurrency_key(concurrency_key: str | None) -> dict[str, Any] | None:
    if not concurrency_key:
        return None
    return fetch_one(
        """
        SELECT *
        FROM task_runs
        WHERE concurrency_key = :concurrency_key
          AND status IN ('queued', 'running')
        ORDER BY id DESC
        LIMIT 1
        """,
        {"concurrency_key": concurrency_key},
    )


def list_task_runs(
    *,
    limit: int = 50,
    status: str | None = None,
    task_type: str | None = None,
    account_id: int | None = None,
    created_by_user_id: int | None = None,
    include_system: bool = False,
    use_cache: bool = False,
) -> list[dict[str, Any]]:
    if use_cache:
        key = cache_key(
            "task_runs",
            f"limit={int(limit)}",
            f"status={status or 'all'}",
            f"type={task_type or 'all'}",
            f"account={account_id if account_id is not None else 'all'}",
            f"user={created_by_user_id if created_by_user_id is not None else 'all'}",
            f"include_system={int(bool(include_system))}",
        )
        return get_or_set_json(
            key,
            lambda: list_task_runs(
                limit=limit,
                status=status,
                task_type=task_type,
                account_id=account_id,
                created_by_user_id=created_by_user_id,
                include_system=include_system,
                use_cache=False,
            ),
            ttl_seconds=TASK_LIST_REDIS_TTL_SECONDS,
        )

    where: list[str] = []
    params: dict[str, Any] = {"limit": int(limit)}
    if status:
        where.append("status = :status")
        params["status"] = status
    if task_type:
        where.append("task_type = :task_type")
        params["task_type"] = task_type
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = int(account_id)
    if created_by_user_id is not None:
        if include_system:
            where.append("(created_by_user_id = :created_by_user_id OR created_by_user_id IS NULL)")
        else:
            where.append("created_by_user_id = :created_by_user_id")
        params["created_by_user_id"] = int(created_by_user_id)

    sql = "SELECT * FROM task_runs"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT :limit"
    return fetch_all(sql, params)


def _reuse_or_conflict(
    existing: dict[str, Any],
    *,
    canonical_fingerprint: str,
    task_type: str,
) -> TaskRunRecord:
    if existing_task_matches_fingerprint(existing, canonical_fingerprint):
        return TaskRunRecord(existing, created=False, reuse_reason="single_flight_active")
    raise TaskConcurrencyConflict(task_type=task_type, existing_task_id=_optional_int(existing.get("id")))


def _jsonb(value: dict[str, Any] | None) -> str:
    return json.dumps(value or {}, ensure_ascii=False, default=str)
