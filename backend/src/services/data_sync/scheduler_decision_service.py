"""Persistent audit and alert boundary for expected scheduler decisions."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from typing import Any, Mapping

from src.infrastructure.metrics import record_scheduler_gate_decision
from src.infrastructure.postgres import fetch_one
from src.services.data_sync.task_run_service import (
    create_task_run,
    mark_task_running,
    mark_task_succeeded,
    task_run_should_dispatch,
)
from src.services.ops.notification_service import notify


AUDIT_TASK_TYPE = "scheduler.gate_decision"
EXPECTED_POSTMARKET_TASKS = frozenset(
    {
        "market.research_snapshot_pipeline",
        "risk_model.daily_backfill",
        "factor.history_backfill",
    }
)


def record_postmarket_gate_decision(
    *,
    expected_task: str,
    gate: Mapping[str, Any],
) -> dict[str, Any]:
    """Persist one daily expected-task gate decision and emit a missed-round alert.

    The audit row is a terminal ``task_runs`` record, reusing the existing task
    lifecycle and system-health visibility instead of adding another state
    table.  The notification uses the same ``notify``/``notification_logs``
    outlet as task and OOM-related system health alerts.
    """

    expected = str(expected_task)
    if expected not in EXPECTED_POSTMARKET_TASKS:
        raise ValueError(f"unsupported expected postmarket task: {expected}")
    decision = "queued" if gate.get("should_queue") is True else "skipped"
    reason = _stable_reason(gate.get("reason"))
    decision_date = _decision_date(gate.get("now"))
    result = {
        "ok": True,
        "expected_task": expected,
        "decision": decision,
        "reason": reason,
        "decision_date": decision_date.isoformat(),
        "target_trade_date": gate.get("target_trade_date"),
        "required_datasets": list(gate.get("required_datasets") or []),
        "latest": dict(gate.get("latest") or {}),
    }
    digest = hashlib.sha256(
        f"{expected}\0{decision_date.isoformat()}\0{decision}\0{reason}".encode("utf-8")
    ).hexdigest()[:16]
    task = create_task_run(
        task_type=AUDIT_TASK_TYPE,
        payload=result,
        idempotency_key=f"scheduler:gate-decision:{expected}:{decision_date.isoformat()}:{digest}",
        max_retries=0,
        timeout_seconds=60,
    )
    if task_run_should_dispatch(task):
        running = mark_task_running(int(task["id"]), stage="recording scheduler gate decision")
        if running is None:
            raise RuntimeError("scheduler gate decision audit could not be claimed")
        terminal = mark_task_succeeded(int(task["id"]), result=result)
        if terminal is None:
            raise RuntimeError("scheduler gate decision audit could not be finalized")
        task = terminal
    record_scheduler_gate_decision(expected, decision, reason)
    alert = _emit_missing_round_alert(expected=expected, current=result) if decision == "skipped" else None
    return {"task_run_id": task.get("id"), **result, "alert": alert}


def _emit_missing_round_alert(*, expected: str, current: Mapping[str, Any]) -> dict[str, Any] | None:
    decision_date = date.fromisoformat(str(current["decision_date"]))
    previous = fetch_one(
        """
        SELECT result
        FROM task_runs
        WHERE task_type = :audit_task_type
          AND status = 'succeeded'
          AND result->>'expected_task' = :expected_task
          AND (result->>'decision_date')::date < :decision_date
        ORDER BY (result->>'decision_date')::date DESC, id DESC
        LIMIT 1
        """,
        {
            "audit_task_type": AUDIT_TASK_TYPE,
            "expected_task": expected,
            "decision_date": decision_date,
        },
    )
    previous_result = _mapping(previous.get("result")) if previous else {}
    if previous_result.get("decision") != "skipped":
        return None

    title = f"Scheduler expected task missing: {expected}"
    # tenant-ok: scheduler health alert dedup is an ops-level all-user notification title scan.
    already_sent = fetch_one(
        """
        SELECT id
        FROM notification_logs
        WHERE title = :title
          AND created_at >= :decision_date
        ORDER BY id DESC
        LIMIT 1
        """,
        {"title": title, "decision_date": decision_date},
    )
    if already_sent:
        return {"deduplicated": True, "notification_log_id": already_sent.get("id")}
    payload = {
        "event_type": "scheduler.expected_task_missing",
        "expected_task": expected,
        "decision": "skipped",
        "reason": current.get("reason"),
        "decision_date": current.get("decision_date"),
        "previous_decision_date": previous_result.get("decision_date"),
        "target_trade_date": current.get("target_trade_date"),
    }
    notifications = notify(
        title=title,
        content=json.dumps(payload, ensure_ascii=False, sort_keys=True),
        payload=payload,
    )
    return {"deduplicated": False, "notifications": notifications}


def _decision_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value not in (None, ""):
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
        except ValueError:
            pass
    return date.today()


def _stable_reason(value: Any) -> str:
    reason = "".join(ch for ch in str(value or "unknown") if ch.isalnum() or ch in "_.-")
    return reason[:80] or "unknown"


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return dict(decoded) if isinstance(decoded, Mapping) else {}
    return {}


__all__ = ["AUDIT_TASK_TYPE", "EXPECTED_POSTMARKET_TASKS", "record_postmarket_gate_decision"]
