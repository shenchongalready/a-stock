from __future__ import annotations

from src.services.factor.factor_bench_control import release_factor_bench_flight
from src.services.factor.factor_direction_monitor_service import (
    build_factor_direction_monitor_report,
    save_factor_direction_monitor_snapshot,
)
from src.services.task_handler_parts.common import *  # noqa: F403
from src.services.task_handler_parts.registry import register_task


@register_task("quant.factor_bench")
def _quant_factor_bench_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        result = run_factor_bench(
            payload,
            progress_callback=_task_progress_callback(task_id),
            cancel_check=lambda: is_task_cancellation_requested(task_id),
        )
        if result.get("cancelled") or is_task_cancellation_requested(task_id):
            mark_task_cancelled(task_id, result=result)
            return {"cancelled": True, "result": result}
        return result
    finally:
        release_factor_bench_flight(payload)


@register_task("quant.backtest_run")
def _quant_backtest_run_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = run_backtest(
        payload,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("factor_science.periodic_research")
def _factor_science_periodic_research_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    update_task_progress(task_id, stage="factor science periodic research", progress_current=0, progress_total=1)
    target_months_raw = payload.get("target_months") or [5, 9, 11]
    result = run_factor_science_periodic_research(
        as_of=_parse_date(payload.get("as_of")),
        period_end=_parse_date(payload.get("period_end")),
        target_months=tuple(int(month) for month in target_months_raw),
        coverage_threshold=float(payload.get("coverage_threshold") or 0.95),
        admission_audit_path=str(
            payload.get("admission_audit_path")
            or (
                "resources/governance/"
                "factor-science-001-increment-1a-dedup-admission-20260622100218.json"
            )
        ),
        run_evaluation=bool(payload.get("run_evaluation", True)),
        factor_count=int(payload.get("factor_count") or 461),
        workers=int(payload.get("workers") or 8),
    )
    update_task_progress(
        task_id,
        stage=f"factor science periodic research {result.get('observability_level', 'INFO')}",
        progress_current=1,
        progress_total=1,
    )
    return result


@register_task("factor.direction_monitor")
def _factor_direction_monitor_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """Persist a read-only empirical direction snapshot; never emit a signal."""

    update_task_progress(task_id, stage="factor direction monitor", progress_current=0, progress_total=1)
    report = build_factor_direction_monitor_report(as_of=_parse_date(payload.get("as_of")))
    if report.get("as_of") is None:
        return {**report, "persisted": False, "execution_status": "READ_ONLY_NOT_EXECUTABLE"}
    snapshot = save_factor_direction_monitor_snapshot(report=report)
    update_task_progress(task_id, stage="factor direction monitor done", progress_current=1, progress_total=1)
    return {
        "status": report.get("status"),
        "as_of": report.get("as_of"),
        "persisted": True,
        "snapshot_id": snapshot.get("id"),
        "read_only": True,
        "execution_status": snapshot.get("execution_status") or "READ_ONLY_NOT_EXECUTABLE",
        "missing": report.get("missing") or {},
    }

@register_task("trade_journal.analyze")
def _trade_journal_analyze_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = run_trade_journal_analysis(
        payload,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("shadow_account.analyze")
def _shadow_account_analyze_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = run_shadow_account_analysis(
        payload,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("risk_model.daily_backfill")
def _risk_model_daily_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    start_date = _parse_date(payload.get("start_date"))
    end_date = _parse_date(payload.get("end_date"))
    if start_date is None or end_date is None:
        raise ValueError("start_date and end_date are required")
    result = run_risk_model_daily_backfill(
        start_date=start_date,
        end_date=end_date,
        max_units=int(payload.get("max_units") or 1),
        task_run_id=task_id,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("risk_model.bulk_backfill")
def _risk_model_bulk_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    start_date = _parse_date(payload.get("start_date"))
    end_date = _parse_date(payload.get("end_date"))
    if start_date is None or end_date is None:
        raise ValueError("start_date and end_date are required")
    result = run_risk_model_bulk_backfill(
        start_date=start_date,
        end_date=end_date,
        workers=int(payload.get("workers") or 1),
        max_units=(int(payload["max_units"]) if payload.get("max_units") is not None else None),
        force_exposures=bool(payload.get("force_exposures", False)),
        force_exposure_start=_parse_date(payload.get("force_exposure_start")),
        force_exposure_end=_parse_date(payload.get("force_exposure_end")),
        task_run_id=task_id,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

__all__ = ['_quant_factor_bench_task', '_quant_backtest_run_task', '_factor_science_periodic_research_task', '_factor_direction_monitor_task', '_trade_journal_analyze_task', '_shadow_account_analyze_task', '_risk_model_daily_backfill_task', '_risk_model_bulk_backfill_task']
