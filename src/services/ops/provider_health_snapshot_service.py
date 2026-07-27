from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import text

from src.infrastructure.cache import cache_key, get_or_set_json, set_json
from src.infrastructure.postgres import (
    fetch_all,
    fetch_one,
    fetch_val,
    session_scope,
)
from src.infrastructure.tushare_client import get_tushare_runtime_telemetry
from src.services.data_sync.data_source_health_service import (
    PROVIDER_HEALTH_HISTORY_QUERY_VERSION,
)


PROVIDER_HEALTH_SNAPSHOT_SCOPE = "global"
PROVIDER_HEALTH_QUERY_VERSION = "v1"
PROVIDER_HEALTH_REDIS_TTL_SECONDS = 30


def get_provider_health_snapshot(*, window_minutes: int = 1440, force_refresh: bool = False) -> dict[str, Any]:
    bounded_minutes = _bounded_window(window_minutes)
    if force_refresh:
        return refresh_provider_health_snapshot(window_minutes=bounded_minutes)
    return get_or_set_json(
        _redis_key(window_minutes=bounded_minutes),
        lambda: _load_snapshot(window_minutes=bounded_minutes) or refresh_provider_health_snapshot(window_minutes=bounded_minutes),
        ttl_seconds=PROVIDER_HEALTH_REDIS_TTL_SECONDS,
    )


def refresh_provider_health_snapshot(*, window_minutes: int = 1440) -> dict[str, Any]:
    bounded_minutes = _bounded_window(window_minutes)
    unit_rows = _unit_provider_rows(window_minutes=bounded_minutes)
    providers = [_provider_from_unit_row(row, window_minutes=bounded_minutes) for row in unit_rows]
    providers = _merge_tushare_provider(providers)
    providers.sort(key=lambda item: (item.get("health_rank", 99), item.get("provider") or ""))
    status_counts = _status_counts(providers)
    active_tasks = _active_provider_tasks()
    recent_task_counts = _recent_task_counts(window_minutes=bounded_minutes)
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "query_version": PROVIDER_HEALTH_QUERY_VERSION,
        "snapshot_scope": PROVIDER_HEALTH_SNAPSHOT_SCOPE,
        "window_minutes": bounded_minutes,
        "provider_count": len(providers),
        "status_counts": status_counts,
        "providers": providers,
        "active_tasks": active_tasks,
        "recent_task_counts": recent_task_counts,
    }
    _save_snapshot(result)
    response = {
        **result,
        "query_mode": "provider_health_live_aggregate",
        "snapshot": {
            "snapshot_hit": False,
            "scope": PROVIDER_HEALTH_SNAPSHOT_SCOPE,
            "query_version": PROVIDER_HEALTH_QUERY_VERSION,
            "window_minutes": bounded_minutes,
            "generated_at": result["generated_at"],
            "provider_count": len(providers),
        },
    }
    set_json(_redis_key(window_minutes=bounded_minutes), response, ttl_seconds=PROVIDER_HEALTH_REDIS_TTL_SECONDS)
    return response


def _unit_provider_rows(*, window_minutes: int) -> list[dict[str, Any]]:
    if not _table_exists("data_sync_units"):
        return []
    return _rows(
        """
        SELECT
            COALESCE(provider, 'unknown') AS provider,
            dataset,
            COUNT(*) AS total_units,
            COUNT(*) FILTER (WHERE status = 'PENDING') AS pending_units,
            COUNT(*) FILTER (WHERE status = 'RUNNING') AS running_units,
            COUNT(*) FILTER (WHERE status = 'OK') AS ok_units,
            COUNT(*) FILTER (WHERE status = 'FAILED') AS failed_units,
            COUNT(*) FILTER (WHERE status = 'SKIPPED') AS skipped_units,
            COUNT(*) FILTER (WHERE updated_at >= now() - (CAST(:window_minutes AS integer) * INTERVAL '1 minute')) AS recent_units,
            COUNT(*) FILTER (WHERE status = 'OK' AND finished_at >= now() - (CAST(:window_minutes AS integer) * INTERVAL '1 minute')) AS recent_ok_units,
            COUNT(*) FILTER (WHERE status = 'FAILED' AND updated_at >= now() - (CAST(:window_minutes AS integer) * INTERVAL '1 minute')) AS recent_failed_units,
            COALESCE(SUM(rows_fetched), 0) AS rows_fetched,
            COALESCE(SUM(rows_written), 0) AS rows_written,
            COALESCE(SUM(rows_fetched) FILTER (WHERE updated_at >= now() - (CAST(:window_minutes AS integer) * INTERVAL '1 minute')), 0) AS recent_rows_fetched,
            COALESCE(SUM(rows_written) FILTER (WHERE updated_at >= now() - (CAST(:window_minutes AS integer) * INTERVAL '1 minute')), 0) AS recent_rows_written,
            MIN(window_start) AS window_start_min,
            MAX(window_end) AS window_end_max,
            MAX(updated_at) AS last_unit_update_at,
            MAX(finished_at) AS last_finished_at,
            MAX(heartbeat_at) AS last_heartbeat_at
        FROM data_sync_units
        GROUP BY COALESCE(provider, 'unknown'), dataset
        ORDER BY COALESCE(provider, 'unknown'), dataset
        """,
        {"window_minutes": int(window_minutes)},
    )


def _provider_from_unit_row(row: dict[str, Any], *, window_minutes: int) -> dict[str, Any]:
    total = int(row.get("total_units") or 0)
    failed = int(row.get("failed_units") or 0)
    recent_failed = int(row.get("recent_failed_units") or 0)
    running = int(row.get("running_units") or 0)
    pending = int(row.get("pending_units") or 0)
    recent_ok = int(row.get("recent_ok_units") or 0)
    health = _health_status(total=total, failed=failed, recent_failed=recent_failed, running=running, pending=pending, recent_ok=recent_ok)
    return {
        "provider": str(row.get("provider") or "unknown"),
        "dataset": str(row.get("dataset") or "unknown"),
        "health": health,
        "health_rank": _health_rank(health),
        "window_minutes": int(window_minutes),
        "total_units": total,
        "pending_units": pending,
        "running_units": running,
        "ok_units": int(row.get("ok_units") or 0),
        "failed_units": failed,
        "skipped_units": int(row.get("skipped_units") or 0),
        "recent_units": int(row.get("recent_units") or 0),
        "recent_ok_units": recent_ok,
        "recent_failed_units": recent_failed,
        "rows_fetched": int(row.get("rows_fetched") or 0),
        "rows_written": int(row.get("rows_written") or 0),
        "recent_rows_fetched": int(row.get("recent_rows_fetched") or 0),
        "recent_rows_written": int(row.get("recent_rows_written") or 0),
        "window_start_min": _iso_date(row.get("window_start_min")),
        "window_end_max": _iso_date(row.get("window_end_max")),
        "last_unit_update_at": _iso(row.get("last_unit_update_at")),
        "last_finished_at": _iso(row.get("last_finished_at")),
        "last_heartbeat_at": _iso(row.get("last_heartbeat_at")),
    }


def _merge_tushare_provider(providers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    telemetry = get_tushare_runtime_telemetry()
    totals = telemetry.get("totals") if isinstance(telemetry.get("totals"), dict) else {}
    last_60 = telemetry.get("last_60s") if isinstance(telemetry.get("last_60s"), dict) else {}
    total_calls = int(float(totals.get("total_calls") or 0))
    fail_calls = int(float(totals.get("fail_calls") or 0))
    cooldown_calls = int(float(totals.get("cooldown_calls") or 0))
    health = "ready"
    if cooldown_calls:
        health = "cooldown"
    elif fail_calls and total_calls and fail_calls / max(total_calls, 1) >= 0.1:
        health = "degraded"
    providers.append(
        {
            "provider": "tushare",
            "dataset": "api_calls",
            "health": health if telemetry.get("available") else "unknown",
            "health_rank": _health_rank(health if telemetry.get("available") else "unknown"),
            "telemetry_available": bool(telemetry.get("available")),
            "total_calls": total_calls,
            "success_calls": int(float(totals.get("success_calls") or 0)),
            "fail_calls": fail_calls,
            "cooldown_calls": cooldown_calls,
            "last_api_name": totals.get("last_api_name"),
            "last_status": totals.get("last_status"),
            "last_call_at": totals.get("last_call_at"),
            "last_error_at": totals.get("last_error_at"),
            "last_error": totals.get("last_error"),
            "observed_rpm_last_60s": float(last_60.get("estimated_rpm") or 0.0),
            "recent_calls_last_60s": int(float(last_60.get("calls") or 0)),
        }
    )
    return providers


def _active_provider_tasks() -> list[dict[str, Any]]:
    if not _table_exists("task_runs"):
        return []
    return _rows(
        """
        SELECT id, task_type, status, current_stage, progress_current, progress_total,
               started_at, updated_at, last_heartbeat_at, error_code, error_summary
        FROM task_runs
        WHERE status IN ('queued', 'running')
          AND (
            task_type LIKE 'news.%'
            OR task_type LIKE 'market.%'
            OR task_type LIKE 'fundamental.%'
            OR task_type LIKE 'announcement.%'
            OR task_type LIKE 'event.%'
            OR task_type LIKE 'data.%'
          )
        ORDER BY priority DESC, id DESC
        LIMIT 20
        """
    )


def _recent_task_counts(*, window_minutes: int) -> list[dict[str, Any]]:
    if not _table_exists("task_runs"):
        return []
    return _rows(
        """
        SELECT task_type, status, COUNT(*) AS count, MAX(updated_at) AS latest_update_at
        FROM task_runs
        WHERE updated_at >= now() - (CAST(:window_minutes AS integer) * INTERVAL '1 minute')
        GROUP BY task_type, status
        ORDER BY task_type, status
        """,
        {"window_minutes": int(window_minutes)},
    )


def _health_status(*, total: int, failed: int, recent_failed: int, running: int, pending: int, recent_ok: int) -> str:
    if running > 0:
        return "active"
    if recent_failed > 0:
        return "degraded"
    if total > 0 and failed / max(total, 1) >= 0.2:
        return "degraded"
    if pending > 0 and recent_ok == 0:
        return "queued"
    return "ready"


def _health_rank(value: str) -> int:
    return {"cooldown": 0, "degraded": 1, "active": 2, "queued": 3, "unknown": 4, "ready": 5}.get(value, 9)


def _status_counts(providers: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in providers:
        key = str(item.get("health") or "unknown")
        counts[key] = counts.get(key, 0) + 1
    return counts


def _redis_key(*, window_minutes: int) -> str:
    return cache_key("provider_health_snapshot", PROVIDER_HEALTH_SNAPSHOT_SCOPE, PROVIDER_HEALTH_QUERY_VERSION, f"{int(window_minutes)}m")


def _load_snapshot(*, window_minutes: int) -> dict[str, Any] | None:
    if not _snapshot_table_exists():
        return None
    row = fetch_one(
        """
        SELECT provider_count, status_counts, providers, snapshot, generated_at
        FROM provider_health_snapshots
        WHERE snapshot_scope = :scope
          AND query_version = :query_version
          AND window_minutes = :window_minutes
        """,
        {
            "scope": PROVIDER_HEALTH_SNAPSHOT_SCOPE,
            "query_version": PROVIDER_HEALTH_QUERY_VERSION,
            "window_minutes": int(window_minutes),
        },
    )
    if not row or not isinstance(row.get("snapshot"), dict):
        return None
    snapshot = dict(row["snapshot"])
    generated_at = row.get("generated_at")
    snapshot.update(
        {
            "query_mode": "provider_health_snapshot",
            "snapshot": {
                "snapshot_hit": True,
                "scope": PROVIDER_HEALTH_SNAPSHOT_SCOPE,
                "query_version": PROVIDER_HEALTH_QUERY_VERSION,
                "window_minutes": int(window_minutes),
                "generated_at": _iso(generated_at),
                "provider_count": int(row.get("provider_count") or 0),
            },
        }
    )
    return snapshot


def _save_snapshot(result: dict[str, Any]) -> None:
    if not _snapshot_table_exists():
        return
    providers = result.get("providers") or []
    history_rows = [
        {
            "source_key": str(item.get("provider") or "unknown"),
            "dataset": str(item.get("dataset") or "unknown"),
            "status": str(item.get("health") or "unknown"),
            "latency_ms": item.get("latency_ms"),
            "sample_size": item.get("recent_units"),
            "details": {
                "health_rank": item.get("health_rank"),
                "telemetry_available": item.get("telemetry_available"),
                "pending_units": item.get("pending_units"),
                "running_units": item.get("running_units"),
                "recent_ok_units": item.get("recent_ok_units"),
                "recent_failed_units": item.get("recent_failed_units"),
                "recent_rows_written": item.get("recent_rows_written"),
            },
        }
        for item in providers
        if isinstance(item, dict)
    ]
    params = {
        "scope": PROVIDER_HEALTH_SNAPSHOT_SCOPE,
        "query_version": PROVIDER_HEALTH_QUERY_VERSION,
        "window_minutes": int(result.get("window_minutes") or 1440),
        "provider_count": int(result.get("provider_count") or 0),
        "status_counts": json.dumps(
            result.get("status_counts") or {},
            ensure_ascii=False,
            default=str,
        ),
        "providers": json.dumps(providers, ensure_ascii=False, default=str),
        "snapshot": json.dumps(result, ensure_ascii=False, default=str),
        "observed_at": result.get("generated_at"),
        "history_query_version": PROVIDER_HEALTH_HISTORY_QUERY_VERSION,
        "history_rows": json.dumps(
            history_rows,
            ensure_ascii=False,
            default=str,
        ),
    }
    with session_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO provider_health_snapshots (
                    snapshot_scope, query_version, window_minutes, provider_count,
                    status_counts, providers, snapshot, generated_at
                )
                VALUES (
                    :scope, :query_version, :window_minutes, :provider_count,
                    CAST(:status_counts AS jsonb), CAST(:providers AS jsonb),
                    CAST(:snapshot AS jsonb), now()
                )
                ON CONFLICT (snapshot_scope, query_version, window_minutes)
                DO UPDATE SET
                    provider_count = EXCLUDED.provider_count,
                    status_counts = EXCLUDED.status_counts,
                    providers = EXCLUDED.providers,
                    snapshot = EXCLUDED.snapshot,
                    generated_at = now()
                """
            ),
            params,
        )
        session.execute(
            text(
                """
                INSERT INTO provider_health_history (
                    observed_at, source_kind, source_key, dataset, status,
                    latency_ms, sample_size, query_version, details
                )
                SELECT
                    CAST(:observed_at AS timestamptz),
                    'runtime_provider',
                    item.source_key,
                    item.dataset,
                    item.status,
                    item.latency_ms,
                    item.sample_size,
                    :history_query_version,
                    item.details
                FROM jsonb_to_recordset(CAST(:history_rows AS jsonb)) AS item(
                    source_key text,
                    dataset text,
                    status text,
                    latency_ms integer,
                    sample_size integer,
                    details jsonb
                )
                """
            ),
            params,
        )


def _bounded_window(value: int) -> int:
    return max(5, min(int(value or 1440), 7 * 24 * 60))


def _rows(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return fetch_all(sql, params or {})


def _table_exists(table_name: str) -> bool:
    try:
        return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))
    except Exception:
        return False


def _snapshot_table_exists() -> bool:
    return _table_exists("provider_health_snapshots")


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else str(value) if value else None


def _iso_date(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value) if value else None
