from __future__ import annotations

import os
import socket
import threading
import time
from datetime import datetime, timezone
from typing import Any

from src.config.runtime_env import runtime_env_str
from src.config.settings import settings
from src.infrastructure.postgres import fetch_all, fetch_val
from src.services.data_sync.task_execution_policy import QUEUE_DEFAULT, TASK_QUEUE_NAMES


WORKER_HEARTBEAT_KEY_PREFIX = "a_stock:worker:heartbeat"
WORKER_HEARTBEAT_TTL_SECONDS = 180
WORKER_HEARTBEAT_INTERVAL_SECONDS = 30

_HEARTBEAT_THREAD: threading.Thread | None = None
_HEARTBEAT_THREAD_LOCK = threading.Lock()


def record_worker_heartbeat(*, event: str, task_id: int | None = None, queue_name: str | None = None) -> bool:
    client = _redis_client()
    if client is None:
        return False
    now = datetime.now(timezone.utc).isoformat()
    mapping: dict[str, Any] = {
        "worker_id": _worker_id(),
        "hostname": socket.gethostname(),
        "pid": os.getpid(),
        "queue_name": str(queue_name or _worker_queue_name()),
        "topology": runtime_env_str("ASTOCK_WORKER_TOPOLOGY", "legacy") or "legacy",
        "event": str(event),
        "last_seen_at": now,
    }
    if task_id is not None:
        mapping["task_id"] = int(task_id)
    try:
        key = _heartbeat_key()
        pipe = client.pipeline()
        pipe.hset(key, mapping=mapping)
        pipe.expire(key, WORKER_HEARTBEAT_TTL_SECONDS)
        pipe.execute()
        return True
    except Exception:
        return False


def start_worker_heartbeat_thread(*, interval_seconds: int = WORKER_HEARTBEAT_INTERVAL_SECONDS) -> bool:
    # ST-5 settings 收口(语义保真:严格 "1" 才启·非通用真值集——"true" 依旧不启)
    if runtime_env_str("ASTOCK_WORKER_HEARTBEAT") != "1":
        return False
    global _HEARTBEAT_THREAD
    with _HEARTBEAT_THREAD_LOCK:
        if _HEARTBEAT_THREAD and _HEARTBEAT_THREAD.is_alive():
            return True
        interval = max(5, int(interval_seconds))
        _HEARTBEAT_THREAD = threading.Thread(
            target=_heartbeat_loop,
            args=(interval,),
            name="a-stock-worker-heartbeat",
            daemon=True,
        )
        _HEARTBEAT_THREAD.start()
        return True


def worker_ops_snapshot(*, hours: int = 24) -> dict[str, Any]:
    return {
        "heartbeats": worker_heartbeat_snapshot(),
        "task_queue": task_queue_depth_snapshot(hours=hours),
    }


def worker_heartbeat_snapshot(*, stale_after_seconds: int = WORKER_HEARTBEAT_TTL_SECONDS) -> dict[str, Any]:
    client = _redis_client()
    if client is None:
        return {"active_count": 0, "workers": [], "redis_available": False}
    workers: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    try:
        for raw_key in client.scan_iter(f"{WORKER_HEARTBEAT_KEY_PREFIX}:*"):
            key = _decode(raw_key)
            payload = {_decode(k): _decode(v) for k, v in (client.hgetall(raw_key) or {}).items()}
            last_seen = _parse_iso(payload.get("last_seen_at"))
            age_seconds = (now - last_seen).total_seconds() if last_seen else None
            ttl_seconds = client.ttl(raw_key)
            workers.append(
                {
                    "key": key,
                    "worker_id": payload.get("worker_id"),
                    "hostname": payload.get("hostname"),
                    "pid": _to_int(payload.get("pid")),
                    "queue_name": payload.get("queue_name") or QUEUE_DEFAULT,
                    "topology": payload.get("topology") or "legacy",
                    "event": payload.get("event"),
                    "task_id": _to_int(payload.get("task_id")),
                    "last_seen_at": payload.get("last_seen_at"),
                    "age_seconds": round(age_seconds, 3) if age_seconds is not None else None,
                    "ttl_seconds": int(ttl_seconds) if ttl_seconds is not None and int(ttl_seconds) >= 0 else None,
                    "active": bool(age_seconds is not None and age_seconds <= max(int(stale_after_seconds), 1)),
                }
            )
    except Exception as exc:
        return {"active_count": 0, "workers": [], "redis_available": False, "error": str(exc)[:200]}
    workers.sort(key=lambda row: row.get("last_seen_at") or "", reverse=True)
    active_workers = [row for row in workers if row.get("active")]
    active_by_queue = {
        queue_name: sum(1 for row in active_workers if row.get("queue_name") == queue_name)
        for queue_name in TASK_QUEUE_NAMES
    }
    expected_queues = _expected_queues(workers)
    missing_queues = [queue_name for queue_name in expected_queues if active_by_queue.get(queue_name, 0) <= 0]
    return {
        "active_count": len(active_workers),
        "active_by_queue": active_by_queue,
        "expected_queues": expected_queues,
        "missing_queues": missing_queues,
        "workers": workers[:20],
        "redis_available": True,
        "stale_after_seconds": max(int(stale_after_seconds), 1),
    }


def task_queue_depth_snapshot(*, hours: int = 24) -> dict[str, Any]:
    bounded_hours = max(1, min(int(hours), 168))
    rows = fetch_all(
        """
        SELECT queue_name, status, COUNT(*) AS count,
               COUNT(*) FILTER (
                   WHERE status = 'queued'
                     AND (
                       error_code = 'STALE_QUEUED_REDISPATCH'
                       OR scheduled_at < now() - INTERVAL '5 minutes'
                     )
               ) AS stale_count,
               MIN(scheduled_at) AS oldest_scheduled_at,
               MAX(updated_at) AS latest_updated_at
        FROM task_runs
        WHERE status IN ('queued', 'running')
        GROUP BY queue_name, status
        ORDER BY queue_name, status
        """
    )
    recent_by_type = fetch_all(
        """
        SELECT task_type, status, COUNT(*) AS count
        FROM task_runs
        WHERE created_at >= now() - (:hours * INTERVAL '1 hour')
        GROUP BY task_type, status
        ORDER BY COUNT(*) DESC, task_type, status
        LIMIT 30
        """,
        {"hours": bounded_hours},
    )
    stale_queued = fetch_val(
        """
        SELECT COUNT(*)
        FROM task_runs
        WHERE status = 'queued'
          AND (
            error_code = 'STALE_QUEUED_REDISPATCH'
            OR scheduled_at < now() - INTERVAL '5 minutes'
          )
        """
    )
    totals = {"queued": 0, "running": 0}
    by_queue: dict[str, dict[str, int]] = {
        queue_name: {"queued": 0, "running": 0, "stale_queued": 0}
        for queue_name in TASK_QUEUE_NAMES
    }
    for row in rows:
        status = str(row.get("status") or "")
        queue_name = str(row.get("queue_name") or QUEUE_DEFAULT)
        queue_counts = by_queue.setdefault(queue_name, {"queued": 0, "running": 0, "stale_queued": 0})
        if status in totals:
            count = int(row.get("count") or 0)
            totals[status] += count
            queue_counts[status] += count
        queue_counts["stale_queued"] += int(row.get("stale_count") or 0)
    return {
        "queue_status": rows,
        "by_queue": by_queue,
        "recent_by_type": recent_by_type,
        "queued_total": totals["queued"],
        "running_total": totals["running"],
        "stale_queued_total": int(stale_queued or 0),
    }


def _heartbeat_loop(interval_seconds: int) -> None:
    record_worker_heartbeat(event="startup")
    while True:
        record_worker_heartbeat(event="heartbeat")
        time.sleep(interval_seconds)


def _redis_client() -> Any | None:
    try:
        import redis  # type: ignore

        client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
        client.ping()
        return client
    except Exception:
        return None


def _heartbeat_key() -> str:
    return f"{WORKER_HEARTBEAT_KEY_PREFIX}:{_worker_id()}"


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _worker_queue_name() -> str:
    return runtime_env_str("ASTOCK_WORKER_QUEUE", QUEUE_DEFAULT) or QUEUE_DEFAULT


def _expected_queues(workers: list[dict[str, Any]]) -> list[str]:
    configured = runtime_env_str("ASTOCK_WORKER_EXPECTED_QUEUES")
    if configured:
        requested = {part.strip() for part in configured.split(",") if part.strip()}
        return [queue_name for queue_name in TASK_QUEUE_NAMES if queue_name in requested]
    if any(row.get("topology") == "split" for row in workers):
        return list(TASK_QUEUE_NAMES)
    return []


def _decode(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _to_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
