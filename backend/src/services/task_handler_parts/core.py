from __future__ import annotations

from src.services.task_handler_parts.common import *  # noqa: F403

from src.services.task_handler_parts.registry import register_task
@register_task("infra.smoke")
def _smoke_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    update_task_progress(task_id, stage="smoke", progress_current=1, progress_total=1)
    return {
        "ok": True,
        "task_id": task_id,
        "echo": payload,
    }

@register_task("alert.evaluation")
def _alert_evaluation_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    limit = int(payload.get("limit") or 500)
    update_task_progress(task_id, stage="evaluating alert rules", progress_current=0, progress_total=1)
    result = alert_rule_service.evaluate_alert_rules(limit=limit)
    update_task_progress(task_id, stage="alert evaluation completed", progress_current=1, progress_total=1)
    return result

@register_task("alert.watch_conditions_backfill")
def _alert_watch_conditions_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    limit = int(payload.get("limit") or 1000)
    update_task_progress(task_id, stage="backfilling legacy watch conditions", progress_current=0, progress_total=1)
    result = alert_rule_service.backfill_legacy_watch_conditions(limit=limit)
    update_task_progress(task_id, stage="legacy watch condition backfill completed", progress_current=1, progress_total=1)
    return result

__all__ = ['_smoke_task', '_alert_evaluation_task', '_alert_watch_conditions_backfill_task']
