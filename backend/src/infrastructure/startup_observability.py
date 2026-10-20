from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

_LOCK = threading.Lock()
_STEPS: dict[str, dict[str, Any]] = {}


def record_startup_step(
    name: str,
    *,
    status: str,
    started_at: str | None = None,
    finished_at: str | None = None,
    duration_ms: int | None = None,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    payload: dict[str, Any] = {
        "name": name,
        "status": status,
        "updated_at": _utc_now(),
    }
    if started_at is not None:
        payload["started_at"] = started_at
    if finished_at is not None:
        payload["finished_at"] = finished_at
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    if result is not None:
        payload["result"] = result
    if error is not None:
        payload["error"] = error[:500]

    with _LOCK:
        current = dict(_STEPS.get(name) or {})
        current.update(payload)
        _STEPS[name] = current


def startup_runtime_status() -> dict[str, Any]:
    with _LOCK:
        steps = [dict(item) for item in _STEPS.values()]
    steps.sort(key=lambda item: item.get("started_at") or item.get("updated_at") or "")
    status_counts: dict[str, int] = {}
    for step in steps:
        status = str(step.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    return {
        "generated_at": _utc_now(),
        "status_counts": status_counts,
        "steps": steps,
    }


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
