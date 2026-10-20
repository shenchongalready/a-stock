from __future__ import annotations

from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.services.data_sync.task_outcome_service import (
    ChildOutcome,
    ChildTaskFailed,
    child_exception_outcome,
    classify_child_result,
    missing_child_handler_outcome,
)
from src.services.task_handler_parts.common import *  # noqa: F403
from src.services.task_handler_parts.registry import get_task_handler, register_task

def _run_plan_child(
    *,
    task_id: int,
    parent_task_type: str,
    child_task_type: str,
    handler: TaskHandler | None,
    payload: dict[str, Any],
) -> tuple[ChildOutcome, dict[str, Any] | None]:
    if handler is None:
        return (
            missing_child_handler_outcome(
                task_id=task_id,
                parent_task_type=parent_task_type,
                child_task_type=child_task_type,
            ),
            None,
        )
    try:
        result = handler(task_id, payload)
    except TaskExecutionHalt:
        raise
    except Exception as exc:  # noqa: BLE001 - raw child exception is logged only by the outcome boundary
        return (
            child_exception_outcome(
                exc,
                task_id=task_id,
                parent_task_type=parent_task_type,
                child_task_type=child_task_type,
            ),
            None,
        )
    return (
        classify_child_result(
            result,
            task_id=task_id,
            parent_task_type=parent_task_type,
            child_task_type=child_task_type,
        ),
        result,
    )

def _plan_action_record(
    *,
    action_id: str,
    task_type: str,
    outcome: ChildOutcome,
    result: dict[str, Any] | None,
) -> dict[str, Any]:
    if outcome.succeeded:
        return {"action_id": action_id, "task_type": task_type, "ok": True, "result": result}
    return {
        "action_id": action_id,
        "task_type": task_type,
        "ok": False,
        "error": outcome.public_summary,
    }

def _raise_plan_failures(failures: list[ChildOutcome], summary: dict[str, Any]) -> None:
    if failures:
        child_outcomes = [
            {
                "action_id": item.get("action_id"),
                "task_type": item.get("task_type"),
                "ok": item.get("ok") is True,
                "error": item.get("error"),
            }
            for item in summary.get("results") or []
        ]
        raise ChildTaskFailed(
            failures[0],
            failed_count=len(failures),
            terminal_result={
                "plan_status": summary.get("plan_status"),
                "action_count": summary.get("action_count"),
                "ok_count": summary.get("ok_count"),
                "failed_count": summary.get("failed_count"),
                "child_outcomes": child_outcomes,
            },
        )

@register_task("data.historical_backfill_once")
def _data_historical_backfill_once_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """One-shot historical backfill runner.

    This is intentionally not a recurring scheduler feature. It executes the
    current backfill plan sequentially so heavy historical jobs do not compete
    with each other or with daily incrementals.
    """
    plan = build_data_backfill_plan(
        include_monitor=bool(payload.get("include_monitor", False)),
        max_symbols=int(payload.get("max_symbols") or 10000),
        evidence_mode="execution_live",
    )
    if str(plan.get("status")) == "blocked":
        raise RuntimeError(str(plan.get("reason") or "historical backfill execution facts unavailable"))
    requested_ids = {
        str(value)
        for value in (payload.get("action_ids") or [])
        if str(value).strip()
    }
    actions = [
        action
        for action in sorted(plan.get("actions") or [], key=lambda item: int(item.get("sequence") or 0))
        if str(action.get("readiness")) == "ready_to_queue"
        and (not requested_ids or str(action.get("action_id")) in requested_ids)
    ]
    total = len(actions)
    results: list[dict[str, Any]] = []
    failures: list[ChildOutcome] = []
    update_task_progress(task_id, stage="historical backfill prepared", progress_current=0, progress_total=total)
    for idx, action in enumerate(actions, start=1):
        if is_task_cancellation_requested(task_id):
            result = {"cancelled": True, "completed_actions": len(results), "results": results, "plan": plan}
            mark_task_cancelled(task_id, result=result)
            return result
        task_type = str(action.get("task_type") or "")
        action_id = str(action.get("action_id") or task_type)
        handler = get_task_handler(task_type)
        if task_type == "data.historical_backfill_once":
            handler = None
        update_task_progress(task_id, stage=f"running {action_id}", progress_current=idx - 1, progress_total=total)
        outcome, action_result = _run_plan_child(
            task_id=task_id,
            parent_task_type="data.historical_backfill_once",
            child_task_type=task_type,
            handler=handler,
            payload=dict(action.get("payload") or {}),
        )
        if outcome.cancelled:
            cancelled = {"cancelled": True, "completed_actions": len(results), "results": results, "plan": plan}
            mark_task_cancelled(task_id, result=cancelled)
            return cancelled
        results.append(
            _plan_action_record(
                action_id=action_id,
                task_type=task_type,
                outcome=outcome,
                result=action_result,
            )
        )
        if outcome.failed:
            failures.append(outcome)
        update_task_progress(task_id, stage=f"completed {action_id}", progress_current=idx, progress_total=total)
    summary = {
        "plan_status": plan.get("status"),
        "history_baseline": plan.get("history_baseline"),
        "action_count": total,
        "ok_count": sum(1 for item in results if item.get("ok")),
        "failed_count": sum(1 for item in results if not item.get("ok")),
        "results": results,
        "note": "one-shot historical backfill; use scheduler only for future incrementals",
    }
    _raise_plan_failures(failures, summary)
    return summary

@register_task("data.catchup_once")
def _data_catchup_once_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Run recent missed incrementals based on current local data boundaries."""
    plan = build_data_catchup_plan(
        max_market_days_back=int(payload.get("max_market_days_back") or 60),
        max_symbols=int(payload.get("max_symbols") or 300),
        include_news=bool(payload.get("include_news", True)),
        include_fundamentals=bool(payload.get("include_fundamentals", True)),
        include_followups=bool(payload.get("include_followups", True)),
    )
    requested_ids = {
        str(value)
        for value in (payload.get("action_ids") or [])
        if str(value).strip()
    }
    actions = [
        action
        for action in sorted(plan.get("actions") or [], key=lambda item: int(item.get("sequence") or 0))
        if str(action.get("readiness")) == "ready_to_queue"
        and (not requested_ids or str(action.get("action_id")) in requested_ids)
    ]
    boundary_ids = {"market_incremental_catchup", "market_enrichment_catchup"}
    canonical_ids = {"factor_snapshot_catchup", "event_validation_catchup"}
    # A selected core write can move the derived target.  Keep the candidate
    # actions in the public plan but execute their final-boundary rebuild below.
    if any(str(action.get("action_id")) in boundary_ids for action in actions):
        actions = [action for action in actions if str(action.get("action_id")) not in canonical_ids]
    total = len(actions)
    results: list[dict[str, Any]] = []
    failures: list[ChildOutcome] = []
    update_task_progress(task_id, stage="catch-up plan prepared", progress_current=0, progress_total=total)
    for idx, action in enumerate(actions, start=1):
        if is_task_cancellation_requested(task_id):
            result = {"cancelled": True, "completed_actions": len(results), "results": results, "plan": plan}
            mark_task_cancelled(task_id, result=result)
            return result
        task_type = str(action.get("task_type") or "")
        action_id = str(action.get("action_id") or task_type)
        handler = get_task_handler(task_type)
        if task_type in {"data.catchup_once", "data.historical_backfill_once"}:
            handler = None
        update_task_progress(task_id, stage=f"running {action_id}", progress_current=idx - 1, progress_total=total)
        outcome, action_result = _run_plan_child(
            task_id=task_id,
            parent_task_type="data.catchup_once",
            child_task_type=task_type,
            handler=handler,
            payload=dict(action.get("payload") or {}),
        )
        if outcome.cancelled:
            cancelled = {"cancelled": True, "completed_actions": len(results), "results": results, "plan": plan}
            mark_task_cancelled(task_id, result=cancelled)
            return cancelled
        results.append(
            _plan_action_record(
                action_id=action_id,
                task_type=task_type,
                outcome=outcome,
                result=action_result,
            )
        )
        if outcome.failed:
            failures.append(outcome)
        update_task_progress(task_id, stage=f"completed {action_id}", progress_current=idx, progress_total=total)
    # ADJ-T0 + K-27: after a successful core/enrichment action, read final
    # boundaries once, close any newly visible enrichment gap, then recompute the
    # two compatibility follow-ups as complete canonical pipelines.
    include_followups = bool(payload.get("include_followups", True))
    ran_market = any(item.get("action_id") == "market_incremental_catchup" and item.get("ok") for item in results)
    ran_boundary = any(item.get("action_id") in boundary_ids and item.get("ok") for item in results)
    if include_followups and ran_boundary:
        from src.services.data_sync.data_catchup_plan_service import (
            ALL_MARKET_DATASETS,
            build_canonical_followup_actions,
            build_enrichment_followup_action,
            latest_dataset_dates,
        )

        final_latest = latest_dataset_dates(ALL_MARKET_DATASETS)
        dynamic_actions: list[tuple[dict[str, Any], bool]] = []
        boundary_followup_failed = False
        if ran_market and (not requested_ids or "market_enrichment_catchup" in requested_ids):
            enrichment = build_enrichment_followup_action(
                max_market_days_back=int(payload.get("max_market_days_back") or 60),
                latest=final_latest,
            )
            if enrichment is not None:
                dynamic_actions.append((enrichment, True))

        for followup, is_enrichment in dynamic_actions:
            action_id = f"{followup.get('action_id')}(post-market-recompute)"
            task_type = str(followup.get("task_type") or "")
            update_task_progress(task_id, stage=f"running {action_id}", progress_current=total, progress_total=total + 1)
            outcome, action_result = _run_plan_child(
                task_id=task_id,
                parent_task_type="data.catchup_once",
                child_task_type=task_type,
                handler=get_task_handler(task_type),
                payload=dict(followup.get("payload") or {}),
            )
            if outcome.cancelled:
                cancelled = {"cancelled": True, "completed_actions": len(results), "results": results, "plan": plan}
                mark_task_cancelled(task_id, result=cancelled)
                return cancelled
            results.append(_plan_action_record(action_id=action_id, task_type=task_type, outcome=outcome, result=action_result))
            failures.extend([outcome] if outcome.failed else [])
            boundary_followup_failed = boundary_followup_failed or outcome.failed
            total += 1
            update_task_progress(task_id, stage=f"completed {action_id}", progress_current=total, progress_total=total)
            if is_enrichment and outcome.succeeded:
                final_latest = latest_dataset_dates(ALL_MARKET_DATASETS)

        canonical_requested = not requested_ids or bool(requested_ids & canonical_ids)
        canonical_actions = [] if boundary_followup_failed or not canonical_requested else build_canonical_followup_actions(
            max_symbols=int(payload.get("max_symbols") or 300), sequence=1000, latest=final_latest
        )
        for followup in canonical_actions:
            action_id = str(followup.get("action_id") or "")
            if requested_ids and action_id not in requested_ids:
                continue
            task_type = str(followup.get("task_type") or "")
            update_task_progress(task_id, stage=f"running {action_id}", progress_current=total, progress_total=total + 1)
            outcome, action_result = _run_plan_child(
                task_id=task_id,
                parent_task_type="data.catchup_once",
                child_task_type=task_type,
                handler=get_task_handler(task_type),
                payload=dict(followup.get("payload") or {}),
            )
            if outcome.cancelled:
                cancelled = {"cancelled": True, "completed_actions": len(results), "results": results, "plan": plan}
                mark_task_cancelled(task_id, result=cancelled)
                return cancelled
            results.append(_plan_action_record(action_id=action_id, task_type=task_type, outcome=outcome, result=action_result))
            failures.extend([outcome] if outcome.failed else [])
            total += 1
            update_task_progress(task_id, stage=f"completed {action_id}", progress_current=total, progress_total=total)
    summary = {
        "plan_status": plan.get("status"),
        "target_trade_date": plan.get("target_trade_date"),
        "action_count": total,
        "ok_count": sum(1 for item in results if item.get("ok")),
        "failed_count": sum(1 for item in results if not item.get("ok")),
        "results": results,
        "plan": plan,
        "note": "recent catch-up uses dynamic local data boundaries; historical first-time backfill remains separate",
    }
    _raise_plan_failures(failures, summary)
    return summary
__all__ = ['_data_historical_backfill_once_task', '_data_catchup_once_task']
