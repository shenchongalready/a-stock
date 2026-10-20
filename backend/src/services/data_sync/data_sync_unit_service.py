from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from src.config import lifecycle_observability_config as lifecycle_config
from src.infrastructure.postgres import fetch_all, fetch_one_returning, session_scope


UNIT_PENDING = "PENDING"
UNIT_RUNNING = "RUNNING"
UNIT_STALE = "STALE"
UNIT_OK = "OK"
UNIT_FAILED = "FAILED"
UNIT_SKIPPED = "SKIPPED"
UNIT_BULK_CHUNK_SIZE = 5000


def _jsonb(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, default=str)


def _chunks(values: list[dict[str, Any]], size: int) -> list[list[dict[str, Any]]]:
    chunk_size = max(int(size), 1)
    return [values[index : index + chunk_size] for index in range(0, len(values), chunk_size)]


def prepare_sync_units(
    *,
    group_key: str,
    units: list[dict[str, Any]],
    task_run_id: int | None = None,
) -> dict[str, Any]:
    inserted = 0
    if not units:
        return {"group_key": group_key, "planned": 0, "inserted": 0, "counts": unit_status_counts(group_key)}
    with session_scope() as session:
        for chunk in _chunks(units, UNIT_BULK_CHUNK_SIZE):
            payload = [
                {
                    "dataset": unit.get("dataset"),
                    "provider": unit.get("provider"),
                    "entity_type": unit.get("entity_type"),
                    "entity_id": unit.get("entity_id"),
                    "window_start": unit.get("window_start"),
                    "window_end": unit.get("window_end"),
                    "max_attempts": int(unit.get("max_attempts") or 3),
                    "idempotency_key": unit["idempotency_key"],
                    "metadata": unit.get("metadata") or {},
                }
                for unit in chunk
            ]
            rows = session.execute(
                text(
                    """
                    WITH payload AS (
                        SELECT *
                        FROM jsonb_to_recordset(CAST(:units AS jsonb)) AS x(
                            dataset text,
                            provider text,
                            entity_type text,
                            entity_id text,
                            window_start date,
                            window_end date,
                            max_attempts integer,
                            idempotency_key text,
                            metadata jsonb
                        )
                    )
                    INSERT INTO data_sync_units (
                        task_run_id, group_key, dataset, provider, entity_type, entity_id,
                        window_start, window_end, status, max_attempts, idempotency_key,
                        metadata, created_at, updated_at
                    )
                    SELECT
                        :task_run_id, :group_key, dataset, provider, entity_type, entity_id,
                        window_start, window_end, 'PENDING', COALESCE(max_attempts, 3), idempotency_key,
                        COALESCE(metadata, '{}'::jsonb), now(), now()
                    FROM payload
                    ON CONFLICT (idempotency_key) DO NOTHING
                    RETURNING id
                    """
                ),
                {
                    "task_run_id": task_run_id,
                    "group_key": group_key,
                    "units": _jsonb(payload),
                },
            ).fetchall()
            inserted += len(rows)
    return {
        "group_key": group_key,
        "planned": len(units),
        "inserted": inserted,
        "counts": unit_status_counts(group_key),
    }


def reclaim_stale_units(*, group_key: str | None = None, stale_minutes: int = 30) -> int:
    where = ["status = 'RUNNING'", "heartbeat_at < now() - (:stale_minutes * INTERVAL '1 minute')"]
    params: dict[str, Any] = {"stale_minutes": max(int(stale_minutes), 1)}
    if group_key:
        where.append("group_key = :group_key")
        params["group_key"] = group_key
    rows = fetch_all(
        f"""
        UPDATE data_sync_units
        SET status = 'PENDING',
            locked_at = NULL,
            heartbeat_at = NULL,
            error_code = 'STALE_RUNNING_RECLAIMED',
            error_summary = 'stale running unit reclaimed for retry',
            updated_at = now()
        WHERE {" AND ".join(where)}
        RETURNING id
        """,
        params,
    )
    return len(rows)


def requeue_failed_units(
    *,
    group_key: str,
    error_codes: tuple[str, ...],
    extra_attempts: int = 3,
    reason: str = "retryable failed unit requeued",
) -> int:
    if not error_codes:
        return 0
    rows = fetch_all(
        """
        UPDATE data_sync_units
        SET status = 'PENDING',
            max_attempts = GREATEST(max_attempts, attempt_count + :extra_attempts),
            locked_at = NULL,
            heartbeat_at = NULL,
            error_code = 'RETRYABLE_FAILED_REQUEUED',
            error_summary = :reason,
            updated_at = now()
        WHERE group_key = :group_key
          AND status = 'FAILED'
          AND error_code = ANY(:error_codes)
        RETURNING id
        """,
        {
            "group_key": group_key,
            "error_codes": list(error_codes),
            "extra_attempts": max(int(extra_attempts), 1),
            "reason": reason[:1000],
        },
    )
    return len(rows)


def claim_sync_units(*, group_key: str, limit: int, task_run_id: int | None = None) -> list[dict[str, Any]]:
    return fetch_all(
        """
        WITH picked AS (
            SELECT id
            FROM data_sync_units
            WHERE group_key = :group_key
              AND status IN ('PENDING', 'FAILED', 'STALE')
              AND (status = 'STALE' OR attempt_count < max_attempts)
            ORDER BY id
            LIMIT :limit
            FOR UPDATE SKIP LOCKED
        )
        UPDATE data_sync_units u
        SET status = 'RUNNING',
            task_run_id = COALESCE(:task_run_id, task_run_id),
            attempt_count = attempt_count + 1,
            locked_at = now(),
            heartbeat_at = now(),
            started_at = COALESCE(started_at, now()),
            finished_at = NULL,
            error_code = NULL,
            error_summary = NULL,
            updated_at = now()
        FROM picked
        WHERE u.id = picked.id
        RETURNING u.*
        """,
        {"group_key": group_key, "limit": max(int(limit), 1), "task_run_id": task_run_id},
    )


class StaleUnitRecoveryError(RuntimeError):
    """Raised when an exact stale-unit recovery set is not safe to apply."""


class FalseSuccessRecoveryError(RuntimeError):
    """Raised when an exact false-success task/unit pair is not safe to change."""


class UnitOwnershipLostError(RuntimeError):
    """Raised when a stale unit owner attempts to checkpoint or finalize."""


def mark_running_units_stale(
    unit_ids: list[int],
    *,
    group_key: str,
) -> list[dict[str, Any]]:
    """Atomically mark only the listed RUNNING units as STALE.

    Attempt counters and the existing error reason are deliberately preserved.
    STALE is claimable by a future bounded/full backfill, while clearing the
    abandoned lock and heartbeat prevents the old owner from looking live.
    """

    normalized = [int(value) for value in unit_ids]
    if not normalized:
        raise ValueError("at least one unit id is required")
    if any(value <= 0 for value in normalized):
        raise ValueError("unit ids must be positive")
    if len(set(normalized)) != len(normalized):
        raise ValueError("unit ids must be unique")
    if not str(group_key).strip():
        raise ValueError("group_key is required")

    fields = """
        id, group_key, task_run_id, window_start, window_end, status,
        attempt_count, max_attempts, error_code, error_summary,
        locked_at, heartbeat_at, started_at, finished_at, updated_at
    """
    params = {"unit_ids": normalized, "group_key": str(group_key)}
    with session_scope() as session:
        before_rows = [
            dict(row)
            for row in session.execute(
                text(
                    f"""
                    SELECT {fields}
                    FROM data_sync_units
                    WHERE id = ANY(:unit_ids)
                    FOR UPDATE
                    """
                ),
                params,
            ).mappings()
        ]
        by_id = {int(row["id"]): row for row in before_rows}
        missing = [unit_id for unit_id in normalized if unit_id not in by_id]
        wrong_group = [
            unit_id
            for unit_id in normalized
            if unit_id in by_id and by_id[unit_id]["group_key"] != group_key
        ]
        not_running = [
            unit_id
            for unit_id in normalized
            if unit_id in by_id and by_id[unit_id]["status"] != UNIT_RUNNING
        ]
        if missing or wrong_group or not_running:
            raise StaleUnitRecoveryError(
                "exact stale-unit set rejected: "
                f"missing={missing}, wrong_group={wrong_group}, "
                f"not_running={not_running}"
            )

        after_rows = [
            dict(row)
            for row in session.execute(
                text(
                    f"""
                    UPDATE data_sync_units
                    SET status = 'STALE',
                        locked_at = NULL,
                        heartbeat_at = NULL,
                        updated_at = now()
                    WHERE id = ANY(:unit_ids)
                      AND group_key = :group_key
                      AND status = 'RUNNING'
                    RETURNING {fields}
                    """
                ),
                params,
            ).mappings()
        ]
        after_by_id = {int(row["id"]): row for row in after_rows}
        if set(after_by_id) != set(normalized):
            raise StaleUnitRecoveryError("exact stale-unit update lost a locked row")
        for unit_id in normalized:
            before = by_id[unit_id]
            after = after_by_id[unit_id]
            preserved = ("attempt_count", "max_attempts", "error_code", "error_summary")
            if any(before[field] != after[field] for field in preserved):
                raise StaleUnitRecoveryError(
                    f"unit {unit_id} attempt/reason changed during stale recovery"
                )

    return [
        {"unit_id": unit_id, "before": by_id[unit_id], "after": after_by_id[unit_id]}
        for unit_id in normalized
    ]


def invalidate_false_success_task_unit(
    *,
    task_id: int,
    unit_id: int,
    group_key: str = "risk-model:daily",
) -> dict[str, Any]:
    """Invalidate one approved checkpoint and revert its false success.

    Both rows are locked and changed in one transaction.  Exact task/unit
    ownership, group, and terminal states are mandatory; business outputs are
    deliberately untouched.
    """

    normalized_task_id = int(task_id)
    normalized_unit_id = int(unit_id)
    if normalized_task_id <= 0 or normalized_unit_id <= 0:
        raise ValueError("task_id and unit_id must be positive")
    if not str(group_key).strip():
        raise ValueError("group_key is required")
    params = {
        "task_id": normalized_task_id,
        "unit_id": normalized_unit_id,
        "group_key": str(group_key),
    }
    state_sql = """
        SELECT
            jsonb_build_object(
                'id', task_row.id,
                'task_type', task_row.task_type,
                'idempotency_key', task_row.idempotency_key,
                'status', task_row.status,
                'current_stage', task_row.current_stage,
                'error_code', task_row.error_code,
                'error_summary', task_row.error_summary,
                'started_at', task_row.started_at,
                'finished_at', task_row.finished_at,
                'updated_at', task_row.updated_at
            ) AS task,
            jsonb_build_object(
                'id', unit_row.id,
                'task_run_id', unit_row.task_run_id,
                'group_key', unit_row.group_key,
                'dataset', unit_row.dataset,
                'window_start', unit_row.window_start,
                'window_end', unit_row.window_end,
                'status', unit_row.status,
                'attempt_count', unit_row.attempt_count,
                'max_attempts', unit_row.max_attempts,
                'rows_fetched', unit_row.rows_fetched,
                'rows_written', unit_row.rows_written,
                'error_code', unit_row.error_code,
                'error_summary', unit_row.error_summary,
                'metadata', unit_row.metadata,
                'locked_at', unit_row.locked_at,
                'heartbeat_at', unit_row.heartbeat_at,
                'started_at', unit_row.started_at,
                'finished_at', unit_row.finished_at,
                'updated_at', unit_row.updated_at
            ) AS unit
        FROM task_runs AS task_row
        JOIN data_sync_units AS unit_row
          ON unit_row.task_run_id = task_row.id
        WHERE task_row.id = :task_id
          AND unit_row.id = :unit_id
        FOR UPDATE OF task_row, unit_row
    """
    with session_scope() as session:
        before_result = session.execute(text(state_sql), params).mappings()
        before_rows = [dict(row) for row in before_result]
        if len(before_rows) != 1:
            raise FalseSuccessRecoveryError("exact task/unit pair not found")
        before = before_rows[0]
        task_before = dict(before["task"])
        unit_before = dict(before["unit"])
        blockers: list[str] = []
        if str(task_before.get("status")) != "succeeded":
            blockers.append("task_not_succeeded")
        if str(unit_before.get("status")) != UNIT_OK:
            blockers.append("unit_not_ok")
        if str(unit_before.get("group_key")) != str(group_key):
            blockers.append("wrong_group")
        if blockers:
            raise FalseSuccessRecoveryError(
                f"exact task/unit pair rejected: {','.join(blockers)}"
            )

        session.execute(
            text(
                """
                UPDATE data_sync_units
                SET status = 'FAILED',
                    error_code = 'FALSE_SUCCESS_INPUT_STALE',
                    error_summary = 'false_success_input_stale',
                    locked_at = NULL,
                    heartbeat_at = NULL,
                    finished_at = now(),
                    metadata = (COALESCE(metadata, '{}'::jsonb) - 'risk_model_checkpoint')
                        || jsonb_build_object(
                            'risk_model_checkpoint_invalidation',
                            jsonb_build_object(
                                'reason', 'false_success_input_stale',
                                'task_id', :task_id,
                                'unit_id', :unit_id,
                                'invalidated_at', now()
                            )
                        ),
                    updated_at = now()
                WHERE id = :unit_id
                  AND task_run_id = :task_id
                  AND group_key = :group_key
                  AND status = 'OK'
                """
            ),
            params,
        )
        session.execute(
            text(
                """
                UPDATE task_runs
                SET status = 'failed',
                    current_stage = 'failed',
                    error_code = 'FALSE_SUCCESS_INPUT_STALE',
                    error_summary = 'false_success_input_stale',
                    result = COALESCE(result, '{}'::jsonb) || jsonb_build_object(
                        'false_success_invalidation',
                        jsonb_build_object(
                            'reason', 'false_success_input_stale',
                            'task_id', :task_id,
                            'unit_id', :unit_id,
                            'invalidated_at', now()
                        )
                    ),
                    deadline_at = NULL,
                    last_heartbeat_at = NULL,
                    execution_token = NULL,
                    worker_id = NULL,
                    lease_expires_at = NULL,
                    finished_at = now(),
                    updated_at = now()
                WHERE id = :task_id
                  AND status = 'succeeded'
                """
            ),
            params,
        )
        after_rows = [
            dict(row)
            for row in session.execute(text(state_sql), params).mappings()
        ]
        if len(after_rows) != 1:
            raise FalseSuccessRecoveryError("exact task/unit pair disappeared during update")
        after = after_rows[0]
        if (
            str(after["task"].get("status")) != "failed"
            or str(after["unit"].get("status")) != UNIT_FAILED
            or "risk_model_checkpoint" in (after["unit"].get("metadata") or {})
        ):
            raise FalseSuccessRecoveryError("exact task/unit postcondition failed")
    return {
        "task_id": normalized_task_id,
        "unit_id": normalized_unit_id,
        "before": before,
        "after": after,
    }


def heartbeat_units(unit_ids: list[int]) -> int:
    if not unit_ids:
        return 0
    rows = fetch_all(
        """
        UPDATE data_sync_units
        SET heartbeat_at = now(), updated_at = now()
        WHERE id = ANY(:unit_ids) AND status = 'RUNNING'
        RETURNING id
        """,
        {"unit_ids": [int(value) for value in unit_ids]},
    )
    return len(rows)


def checkpoint_running_unit(
    unit_id: int,
    *,
    task_run_id: int,
    attempt_count: int,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Merge metadata while fencing on the current task and attempt owner."""

    row = fetch_one_returning(
        """
        UPDATE data_sync_units
        SET metadata = COALESCE(metadata, '{}'::jsonb) || CAST(:metadata AS jsonb),
            heartbeat_at = now(),
            updated_at = now()
        WHERE id = :unit_id
          AND status = 'RUNNING'
          AND task_run_id = :task_run_id
          AND attempt_count = :attempt_count
        RETURNING *
        """,
        {
            "unit_id": int(unit_id),
            "task_run_id": int(task_run_id),
            "attempt_count": int(attempt_count),
            "metadata": _jsonb(metadata),
        },
    )
    if row is None:
        raise UnitOwnershipLostError(
            f"unit {int(unit_id)} is no longer owned by task {int(task_run_id)} "
            f"attempt {int(attempt_count)}"
        )
    return row


def mark_unit_ok_fenced(
    unit_id: int,
    *,
    task_run_id: int,
    attempt_count: int,
    rows_fetched: int = 0,
    rows_written: int = 0,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _mark_unit_fenced(
        unit_id,
        task_run_id=task_run_id,
        attempt_count=attempt_count,
        status=UNIT_OK,
        rows_fetched=rows_fetched,
        rows_written=rows_written,
        error_code=None,
        error_summary=None,
        metadata=metadata,
    )


def mark_unit_failed_fenced(
    unit_id: int,
    *,
    task_run_id: int,
    attempt_count: int,
    error_code: str = "UNIT_FAILED",
    error_summary: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return _mark_unit_fenced(
        unit_id,
        task_run_id=task_run_id,
        attempt_count=attempt_count,
        status=UNIT_FAILED,
        rows_fetched=0,
        rows_written=0,
        error_code=error_code,
        error_summary=error_summary,
        metadata=metadata,
    )


def _mark_unit_fenced(
    unit_id: int,
    *,
    task_run_id: int,
    attempt_count: int,
    status: str,
    rows_fetched: int,
    rows_written: int,
    error_code: str | None,
    error_summary: str | None,
    metadata: dict[str, Any] | None,
) -> dict[str, Any]:
    row = fetch_one_returning(
        """
        UPDATE data_sync_units
        SET status = :status,
            rows_fetched = :rows_fetched,
            rows_written = :rows_written,
            heartbeat_at = now(),
            finished_at = now(),
            error_code = :error_code,
            error_summary = :error_summary,
            metadata = COALESCE(metadata, '{}'::jsonb) || CAST(:metadata AS jsonb),
            updated_at = now()
        WHERE id = :unit_id
          AND status = 'RUNNING'
          AND task_run_id = :task_run_id
          AND attempt_count = :attempt_count
        RETURNING *
        """,
        {
            "unit_id": int(unit_id),
            "task_run_id": int(task_run_id),
            "attempt_count": int(attempt_count),
            "status": status,
            "rows_fetched": int(rows_fetched),
            "rows_written": int(rows_written),
            "error_code": error_code,
            "error_summary": (error_summary or "")[:1000] if error_summary else None,
            "metadata": _jsonb(metadata),
        },
    )
    if row is None:
        raise UnitOwnershipLostError(
            f"unit {int(unit_id)} terminal write lost task/attempt ownership"
        )
    return row


def release_running_units(unit_ids: list[int], *, reason: str = "released before processing") -> int:
    if not unit_ids:
        return 0
    rows = fetch_all(
        """
        UPDATE data_sync_units
        SET status = 'PENDING',
            locked_at = NULL,
            heartbeat_at = NULL,
            error_code = 'RUNNING_RELEASED',
            error_summary = :reason,
            updated_at = now()
        WHERE id = ANY(:unit_ids) AND status = 'RUNNING'
        RETURNING id
        """,
        {"unit_ids": [int(value) for value in unit_ids], "reason": reason[:1000]},
    )
    return len(rows)


def mark_unit_ok(
    unit_id: int,
    *,
    rows_fetched: int = 0,
    rows_written: int = 0,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    return _mark_unit(
        unit_id,
        status=UNIT_OK,
        rows_fetched=rows_fetched,
        rows_written=rows_written,
        error_code=None,
        error_summary=None,
        metadata=metadata,
    )


def mark_units_ok_bulk(
    unit_ids: list[int],
    *,
    rows_fetched: int = 1,
    rows_written: int = 1,
    metadata_by_unit_id: dict[int, dict[str, Any]] | None = None,
) -> int:
    if not unit_ids:
        return 0
    metadata_by_unit_id = metadata_by_unit_id or {}
    payload = [
        {
            "unit_id": int(unit_id),
            "rows_fetched": int(rows_fetched),
            "rows_written": int(rows_written),
            "metadata": metadata_by_unit_id.get(int(unit_id)) or {},
        }
        for unit_id in unit_ids
    ]
    rows = fetch_all(
        """
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:items AS jsonb)) AS x(
                unit_id bigint,
                rows_fetched integer,
                rows_written integer,
                metadata jsonb
            )
        )
        UPDATE data_sync_units u
        SET status = 'OK',
            rows_fetched = payload.rows_fetched,
            rows_written = payload.rows_written,
            heartbeat_at = now(),
            finished_at = now(),
            error_code = NULL,
            error_summary = NULL,
            metadata = COALESCE(u.metadata, '{}'::jsonb) || COALESCE(payload.metadata, '{}'::jsonb),
            updated_at = now()
        FROM payload
        WHERE u.id = payload.unit_id
          AND u.status = 'RUNNING'
        RETURNING u.id
        """,
        {"items": _jsonb(payload)},
    )
    return len(rows)


def mark_unit_failed(
    unit_id: int,
    *,
    error_code: str = "UNIT_FAILED",
    error_summary: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    return _mark_unit(
        unit_id,
        status=UNIT_FAILED,
        rows_fetched=0,
        rows_written=0,
        error_code=error_code,
        error_summary=error_summary,
        metadata=metadata,
    )


def mark_unit_skipped(
    unit_id: int,
    *,
    reason: str,
    metadata: dict[str, Any] | None = None,
    rows_fetched: int = 0,
    rows_written: int = 0,
) -> dict[str, Any] | None:
    return _mark_unit(
        unit_id,
        status=UNIT_SKIPPED,
        rows_fetched=rows_fetched,
        rows_written=rows_written,
        error_code="SKIPPED",
        error_summary=reason,
        metadata=metadata,
    )


def _mark_unit(
    unit_id: int,
    *,
    status: str,
    rows_fetched: int,
    rows_written: int,
    error_code: str | None,
    error_summary: str | None,
    metadata: dict[str, Any] | None,
) -> dict[str, Any] | None:
    return fetch_one_returning(
        """
        UPDATE data_sync_units
        SET status = :status,
            rows_fetched = :rows_fetched,
            rows_written = :rows_written,
            heartbeat_at = now(),
            finished_at = now(),
            error_code = :error_code,
            error_summary = :error_summary,
            metadata = COALESCE(metadata, '{}'::jsonb) || CAST(:metadata AS jsonb),
            updated_at = now()
        WHERE id = :unit_id
        RETURNING *
        """,
        {
            "unit_id": int(unit_id),
            "status": status,
            "rows_fetched": int(rows_fetched),
            "rows_written": int(rows_written),
            "error_code": error_code,
            "error_summary": (error_summary or "")[:1000] if error_summary else None,
            "metadata": _jsonb(metadata),
        },
    )


def unit_status_counts(group_key: str | None = None) -> dict[str, int]:
    where = ""
    params: dict[str, Any] = {}
    if group_key:
        where = "WHERE group_key = :group_key"
        params["group_key"] = group_key
    rows = fetch_all(
        f"""
        SELECT status, COUNT(*) AS count
        FROM data_sync_units
        {where}
        GROUP BY status
        """,
        params,
    )
    counts = {
        UNIT_PENDING: 0,
        UNIT_RUNNING: 0,
        UNIT_STALE: 0,
        UNIT_OK: 0,
        UNIT_FAILED: 0,
        UNIT_SKIPPED: 0,
    }
    for row in rows:
        counts[str(row["status"])] = int(row["count"] or 0)
    return counts


def list_recent_units(*, limit: int = 50, status: str | None = None) -> list[dict[str, Any]]:
    where: list[str] = []
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 500))}
    if status:
        where.append("status = :status")
        params["status"] = status
    sql = "SELECT * FROM data_sync_units"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC, id DESC LIMIT :limit"
    return fetch_all(sql, params)


def cleanup_terminal_sync_units(
    *,
    now: datetime | None = None,
    batch_size: int | None = None,
    max_batches: int | None = None,
    max_wall_seconds: int | None = None,
) -> dict[str, Any]:
    """Delete old terminal sync units in bounded, independently committed batches.

    Active units and units linked to an active TaskRun are outside the candidate
    relation.  Every batch is a short transaction guarded by ``SKIP LOCKED`` so
    concurrent maintenance runs cannot delete the same row.
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    ok_cutoff = current - timedelta(
        days=lifecycle_config.DATA_SYNC_UNIT_SUCCESS_RETENTION_DAYS
    )
    failed_cutoff = current - timedelta(
        days=lifecycle_config.DATA_SYNC_UNIT_FAILED_RETENTION_DAYS
    )
    bounded_batch = min(
        max(
            int(
                batch_size
                or lifecycle_config.DATA_SYNC_UNIT_RETENTION_BATCH_SIZE
            ),
            1,
        ),
        10_000,
    )
    bounded_batches = min(
        max(
            int(
                max_batches
                or lifecycle_config.DATA_SYNC_UNIT_RETENTION_MAX_BATCHES
            ),
            1,
        ),
        10,
    )
    wall_seconds = max(
        int(
            max_wall_seconds
            or lifecycle_config.DATA_SYNC_UNIT_RETENTION_MAX_WALL_SECONDS
        ),
        1,
    )
    cutoffs = {
        UNIT_OK: ok_cutoff,
        UNIT_SKIPPED: ok_cutoff,
        UNIT_FAILED: failed_cutoff,
    }
    by_status = {
        status: {
            "cutoff": cutoff.isoformat(),
            "candidate": 0,
            "deleted": 0,
        }
        for status, cutoff in cutoffs.items()
    }
    started = time.monotonic()
    batches = 0
    deadline_reached = False

    for _ in range(bounded_batches):
        elapsed = time.monotonic() - started
        if elapsed >= wall_seconds:
            deadline_reached = True
            break
        remaining_ms = max(1, int((wall_seconds - elapsed) * 1000))
        with session_scope() as session:
            session.execute(
                text(
                    "SELECT set_config("
                    "'statement_timeout', CAST(:timeout_ms AS text), true)"
                ),
                {"timeout_ms": remaining_ms},
            )
            rows = [
                dict(row)
                for row in session.execute(
                    text(
                        """
                        WITH candidates AS MATERIALIZED (
                            SELECT u.id, u.status
                            FROM data_sync_units AS u
                            WHERE (
                                (
                                    u.status IN ('OK', 'SKIPPED')
                                    AND u.updated_at < :ok_cutoff
                                )
                                OR (
                                    u.status = 'FAILED'
                                    AND u.updated_at < :failed_cutoff
                                )
                            )
                              AND NOT EXISTS (
                                  SELECT 1
                                  FROM task_runs AS task
                                  WHERE task.id = u.task_run_id
                                    AND task.status IN ('queued', 'running')
                              )
                            ORDER BY u.updated_at, u.id
                            LIMIT :batch_size
                            FOR UPDATE OF u SKIP LOCKED
                        ),
                        deleted AS (
                            DELETE FROM data_sync_units AS target
                            USING candidates
                            WHERE target.id = candidates.id
                            RETURNING candidates.status
                        )
                        SELECT status, COUNT(*) AS deleted
                        FROM deleted
                        GROUP BY status
                        ORDER BY status
                        """
                    ),
                    {
                        "ok_cutoff": ok_cutoff,
                        "failed_cutoff": failed_cutoff,
                        "batch_size": bounded_batch,
                    },
                )
                .mappings()
                .all()
            ]
        batch_deleted = 0
        for row in rows:
            status = str(row["status"])
            count = int(row.get("deleted") or 0)
            if status in by_status:
                by_status[status]["candidate"] += count
                by_status[status]["deleted"] += count
            batch_deleted += count
        batches += 1
        if batch_deleted < bounded_batch:
            break

    return {
        "statuses": by_status,
        "batch_size": bounded_batch,
        "batches": batches,
        "max_batches": bounded_batches,
        "deleted": sum(item["deleted"] for item in by_status.values()),
        "deadline_reached": deadline_reached,
    }


def _date_value(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if value in (None, ""):
        return None
    return date.fromisoformat(str(value)[:10])
