from __future__ import annotations

from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.services.data_sync.task_outcome_service import (
    ChildTaskFailed,
    TaskResultContractError,
    child_exception_outcome,
    classify_child_result,
    missing_child_handler_outcome,
    validate_task_result,
)
from src.services.task_handler_parts.common import *  # noqa: F403
from src.services.task_handler_parts.registry import get_task_handler, register_task
from src.services.data_sync.data_freshness_service import collect_derived_data_freshness


@register_task("research.derived_freshness")
def _research_derived_freshness_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    del payload
    update_task_progress(task_id, stage="derived data freshness", progress_current=0, progress_total=1)
    result = collect_derived_data_freshness()
    update_task_progress(task_id, stage="derived data freshness done", progress_current=1, progress_total=1)
    return result


@register_task("portfolio.attribution_snapshot")
def _portfolio_attribution_snapshot_task(
    task_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Build one owner-fenced immutable attribution snapshot."""

    from src.services.account.attribution_snapshot_service import (
        run_attribution_snapshot_task,
    )

    task_checkpoint("attribution_snapshot.handler.before")
    result = run_attribution_snapshot_task(task_id, payload)
    task_checkpoint("attribution_snapshot.handler.after")
    return result


@register_task("data.coverage_snapshot")
def _data_coverage_snapshot_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before data coverage snapshot"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="data coverage snapshot", progress_current=0, progress_total=1)
    result = (
        refresh_data_coverage_snapshot(checkpoint=task_checkpoint)
        if bool(payload.get("force_refresh", True))
        else get_data_coverage_snapshot(force_refresh=False)
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="data coverage snapshot done", progress_current=1, progress_total=1)
    policy_count = int(result.get("policy_count") or 0)
    return {
        "source_latest_date": result.get("source_latest_date"),
        "query_mode": result.get("query_mode"),
        "snapshot": result.get("snapshot"),
        "status": result.get("status"),
        "grade": result.get("grade"),
        "data_quality": result.get("data_quality"),
        "policy_count": policy_count,
        "status_counts": result.get("status_counts"),
        "action_counts": result.get("action_counts"),
        "required_artifacts": {
            "coverage_policies": {
                "present": policy_count > 0,
                "actual": policy_count,
                "minimum": 1,
            },
            "coverage_snapshot": {
                "present": isinstance(result.get("snapshot"), dict),
            },
        },
    }
@register_task("data.coverage_summary_refresh")
def _data_coverage_summary_refresh_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Bootstrap bounded monthly coverage; READY is a no-op unless ``rebuild`` is explicit."""
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before coverage summary refresh"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="data coverage summary refresh", progress_current=0, progress_total=1)
    result = refresh_data_coverage_summary(
        checkpoint=task_checkpoint,
        rebuild=bool(payload.get("rebuild", False)),
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="data coverage summary refresh done", progress_current=1, progress_total=1)
    tables = list(result.get("tables") or [])
    refreshed = result.get("refreshed") or {}
    accounted_tables = sum(1 for table in tables if table in refreshed)
    return {
        "tables": tables,
        "refreshed": refreshed,
        "refreshed_at": result.get("refreshed_at"),
        "required_artifacts": {
            "coverage_tables_accounted": {
                "required": bool(tables),
                "present": not tables or accounted_tables == len(tables),
                "actual": accounted_tables,
                "minimum": len(tables),
            },
        },
    }
@register_task("market.daily_returns_refresh")
def _daily_returns_refresh_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """PA-5-7: rebuild history-relative daily_returns + market_returns (off-peak batch).

    Full recompute (DELETE + INSERT…SELECT over all history) — the same ~25s all-market LAG-window
    scan the risk-model build used to run per build, moved here off its hot path. NOT request-path.
    """
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before daily returns refresh"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="daily returns refresh", progress_current=0, progress_total=1)
    result = refresh_daily_returns(checkpoint=task_checkpoint)
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="daily returns refresh done", progress_current=1, progress_total=1)
    refreshed = result.get("refreshed") or {}
    return {
        "refreshed": refreshed,
        "refreshed_at": result.get("refreshed_at"),
        "required_artifacts": {
            table: {
                "present": int(refreshed.get(table) or 0) > 0,
                "actual": int(refreshed.get(table) or 0),
                "minimum": 1,
            }
            for table in (
                "daily_returns",
                "attribution_market_returns",
                "market_returns",
            )
        },
    }
@register_task("factor.validation_refresh")
def _factor_validation_refresh_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Task ①: warm factor_validation_daily_stats for the research-conclusions endpoint (off-peak).

    Runs validate_factor once per default factor (~102s total) so the request-path endpoint reads
    the warm cache instead of recomputing. NOT a request-path call. Runs after the factor snapshot /
    daily_returns refresh so the validation detail (factor values, returns, risk-model exposures) is fresh.
    """
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before factor validation refresh"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="factor validation refresh", progress_current=0, progress_total=1)
    result = refresh_factor_validation_cache(checkpoint=task_checkpoint)
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="factor validation refresh done", progress_current=1, progress_total=1)
    factors = list(result.get("factors") or [])
    refreshed = result.get("refreshed") or {}
    errors = list(result.get("errors") or [])
    return {
        "factors": factors,
        "refreshed": refreshed,
        "errors": errors,
        "failed_count": len(errors),
        "refreshed_at": result.get("refreshed_at"),
        "required_artifacts": {
            f"factor_validation:{factor}": {
                "present": int(refreshed.get(factor) or 0) > 0,
                "actual": int(refreshed.get(factor) or 0),
                "minimum": 1,
            }
            for factor in factors
        },
    }
@register_task("event.study_snapshot")
def _event_study_snapshot_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before event study snapshot"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="event study snapshot", progress_current=0, progress_total=1)
    window_days = int(payload.get("window_days") or 365)
    result = (
        refresh_event_study_stat_snapshot(window_days=window_days, checkpoint=task_checkpoint)
        if bool(payload.get("force_refresh", True))
        else get_event_study_stat_snapshot(window_days=window_days, force_refresh=False)
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="event study snapshot done", progress_current=1, progress_total=1)
    return {
        "source_latest_date": result.get("source_latest_date"),
        "query_mode": result.get("query_mode"),
        "snapshot": result.get("snapshot"),
        "window_days": result.get("window_days"),
        "sample_count": result.get("sample_count"),
        "horizon_counts": result.get("horizon_counts"),
        "summary": result.get("summary"),
    }

def _run_pipeline_steps(
    task_id: int,
    steps: list[tuple[str, dict[str, Any]]],
    *,
    parent_task_type: str = "pipeline",
) -> dict[str, Any]:
    """按序跑 pipeline 各步。step handler 运行期从 registry 按 task_type 查找(消跨模块符号耦合;
    运行期 registry 早已全填、无注册顺序问题)——未注册即抛,不静默跳过。"""
    total = len(steps)
    results: list[dict[str, Any]] = []
    update_task_progress(task_id, stage="pipeline prepared", progress_current=0, progress_total=total)
    for idx, (step_name, step_payload) in enumerate(steps, start=1):
        task_checkpoint(f"pipeline.{step_name}.before")
        if is_task_cancellation_requested(task_id):
            result = {"cancelled": True, "completed_steps": len(results), "results": results}
            mark_task_cancelled(task_id, result=result)
            return result
        handler = get_task_handler(step_name)
        if handler is None:
            raise ChildTaskFailed(
                missing_child_handler_outcome(
                    task_id=task_id,
                    parent_task_type=parent_task_type,
                    child_task_type=step_name,
                )
            )
        update_task_progress(task_id, stage=f"pipeline running {step_name}", progress_current=idx - 1, progress_total=total)
        try:
            result = handler(task_id, dict(step_payload))
        except TaskExecutionHalt:
            raise
        except Exception as exc:  # noqa: BLE001 - raw child exception is logged only by the outcome boundary
            outcome = child_exception_outcome(
                exc,
                task_id=task_id,
                parent_task_type=parent_task_type,
                child_task_type=step_name,
            )
            raise ChildTaskFailed(outcome) from exc
        task_checkpoint(f"pipeline.{step_name}.after")
        outcome = classify_child_result(
            result,
            task_id=task_id,
            parent_task_type=parent_task_type,
            child_task_type=step_name,
        )
        if outcome.cancelled or is_task_cancellation_requested(task_id):
            cancelled = {"cancelled": True, "completed_steps": len(results), "current_step": step_name, "result": result, "results": results}
            mark_task_cancelled(task_id, result=cancelled)
            return cancelled
        if outcome.failed:
            raise ChildTaskFailed(outcome)
        try:
            validate_task_result(step_name, result)
        except TaskResultContractError as exc:
            contract_outcome = child_exception_outcome(
                exc,
                task_id=task_id,
                parent_task_type=parent_task_type,
                child_task_type=step_name,
            )
            raise ChildTaskFailed(contract_outcome) from exc
        results.append({"step": step_name, "ok": True, "result": result})
        update_task_progress(task_id, stage=f"pipeline completed {step_name}", progress_current=idx, progress_total=total)
    return {"ok": True, "step_count": total, "results": results}

@register_task("market.research_snapshot_pipeline")
def _postmarket_research_snapshot_pipeline_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Run post-market derived research snapshots in dependency order."""
    factor_payload = dict(payload.get("factor_snapshot") or {})
    regime_payload = dict(payload.get("market_regime_snapshot") or {"force_refresh": True})
    coverage_payload = dict(payload.get("data_coverage_snapshot") or {"force_refresh": True})
    summary_payload = dict(payload.get("data_coverage_summary") or {"force_refresh": True})
    daily_returns_payload = dict(payload.get("daily_returns") or {"force_refresh": True})
    factor_validation_payload = dict(payload.get("factor_validation") or {"force_refresh": True})
    return _run_pipeline_steps(
        task_id,
        [
            ("factor.snapshot_backfill", factor_payload),
            ("market.regime_snapshot", regime_payload),
            ("data.coverage_snapshot", coverage_payload),
            ("data.coverage_summary_refresh", summary_payload),
            ("market.daily_returns_refresh", daily_returns_payload),
            ("factor.validation_refresh", factor_validation_payload),
        ],
        parent_task_type="market.research_snapshot_pipeline",
    )

@register_task("event.postmarket_pipeline")
def _postmarket_event_pipeline_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Run post-market event validation before refreshing event-study statistics."""
    validation_payload = dict(payload.get("event_validation") or {})
    study_payload = dict(payload.get("event_study_snapshot") or {"window_days": 365, "force_refresh": True})
    return _run_pipeline_steps(
        task_id,
        [
            ("event.validation_backfill", validation_payload),
            ("event.study_snapshot", study_payload),
        ],
        parent_task_type="event.postmarket_pipeline",
    )

@register_task("provider.health_snapshot")
def _provider_health_snapshot_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before provider health snapshot"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="provider health snapshot", progress_current=0, progress_total=1)
    window_minutes = int(payload.get("window_minutes") or 1440)
    result = (
        refresh_provider_health_snapshot(window_minutes=window_minutes)
        if bool(payload.get("force_refresh", True))
        else get_provider_health_snapshot(window_minutes=window_minutes, force_refresh=False)
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="provider health snapshot done", progress_current=1, progress_total=1)
    return {
        "query_mode": result.get("query_mode"),
        "snapshot": result.get("snapshot"),
        "window_minutes": result.get("window_minutes"),
        "provider_count": result.get("provider_count"),
        "status_counts": result.get("status_counts"),
        "active_tasks": result.get("active_tasks"),
    }

@register_task("report.input_snapshot")
def _report_input_snapshot_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before report input snapshot"})
        return {"cancelled": True}
    ts_code = str(payload.get("ts_code") or "").strip().upper()
    if not ts_code:
        raise ValueError("ts_code is required")
    update_task_progress(task_id, stage=f"report input snapshot {ts_code}", progress_current=0, progress_total=1)
    account_id = int(payload.get("account_id") or 0) or None
    include_research = bool(payload.get("include_research", True))
    include_live_flows = bool(payload.get("include_live_flows", False))
    result = (
        refresh_report_input_snapshot(
            ts_code,
            account_id=account_id,
            include_research=include_research,
            include_live_flows=include_live_flows,
        )
        if bool(payload.get("force_refresh", True))
        else get_report_input_snapshot(
            ts_code,
            account_id=account_id,
            include_research=include_research,
            include_live_flows=include_live_flows,
            force_refresh=False,
        )
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="report input snapshot done", progress_current=1, progress_total=1)
    return {
        "query_mode": result.get("query_mode"),
        "snapshot": result.get("snapshot"),
        "ts_code": result.get("ts_code"),
        "account_id": result.get("account_id"),
        "latest_trade_date": result.get("latest_trade_date"),
        "status": result.get("status"),
        "grade": result.get("grade"),
        "data_quality": result.get("data_quality"),
        "summary": result.get("summary"),
    }

@register_task("portfolio.risk_snapshot")
def _portfolio_risk_snapshot_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before portfolio risk snapshot"})
        return {"cancelled": True}
    user_id = int(payload.get("user_id") or payload.get("created_by_user_id") or 0)
    if user_id <= 0:
        raise ValueError("user_id is required")
    account_id = int(payload.get("account_id") or 0) or None
    portfolio_id = int(payload.get("portfolio_id") or 0) or None
    realtime = bool(payload.get("realtime", True))
    update_task_progress(task_id, stage="portfolio risk snapshot", progress_current=0, progress_total=1)
    result = (
        refresh_portfolio_risk_snapshot(
            user_id=user_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
            realtime=realtime,
            max_single_weight=float(payload.get("max_single_weight") or 0.20),
            max_industry_weight=float(payload.get("max_industry_weight") or 0.35),
            max_drawdown_budget=float(payload.get("max_drawdown_budget") or 0.12),
        )
        if bool(payload.get("force_refresh", True))
        else get_portfolio_risk_snapshot(
            user_id=user_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
            realtime=realtime,
            force_refresh=False,
            max_single_weight=float(payload.get("max_single_weight") or 0.20),
            max_industry_weight=float(payload.get("max_industry_weight") or 0.35),
            max_drawdown_budget=float(payload.get("max_drawdown_budget") or 0.12),
        )
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="portfolio risk snapshot done", progress_current=1, progress_total=1)
    return {
        "query_mode": result.get("query_mode"),
        "snapshot": result.get("snapshot"),
        "user_id": result.get("user_id"),
        "account_id": result.get("account_id"),
        "portfolio_id": result.get("portfolio_id"),
        "latest_trade_date": result.get("latest_trade_date"),
        "summary": result.get("summary"),
    }

__all__ = ['_data_coverage_snapshot_task', '_data_coverage_summary_refresh_task', '_daily_returns_refresh_task', '_factor_validation_refresh_task', '_event_study_snapshot_task', '_run_pipeline_steps', '_postmarket_research_snapshot_pipeline_task', '_postmarket_event_pipeline_task', '_provider_health_snapshot_task', '_report_input_snapshot_task', '_portfolio_risk_snapshot_task']
