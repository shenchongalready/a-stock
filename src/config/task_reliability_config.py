from __future__ import annotations

import os
import socket


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        return max(int(raw), 1)
    except (TypeError, ValueError):
        return default


TASK_RUN_LEASE_SECONDS = max(_positive_int("TASK_RUN_LEASE_SECONDS", 90), 3)
TASK_RUN_LEASE_RENEW_INTERVAL_SECONDS = min(
    _positive_int("TASK_RUN_LEASE_RENEW_INTERVAL_SECONDS", 15),
    max(TASK_RUN_LEASE_SECONDS // 3, 1),
)


def worker_id(queue_name: str) -> str:
    """Stable for one worker process, distinct across hosts/processes/queues."""

    configured = str(os.getenv("ASTOCK_WORKER_ID") or "").strip()
    prefix = configured or f"{socket.gethostname()}:{os.getpid()}"
    return f"{prefix}:{str(queue_name or 'default')}"[:160]
