from __future__ import annotations

from src.services.task_handler_parts.common import *  # noqa: F403

from src.services.task_handler_parts.registry import register_task
@register_task("report.premarket")
def _report_premarket_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before report generation"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="generating premarket report", progress_current=0, progress_total=1)
    result = run_premarket_workflow(
        portfolio_id=payload.get("portfolio_id"),
        account_id=payload.get("account_id"),
        family_id=payload.get("family_id"),
        user_id=payload.get("user_id"),
        llm_profile_id=payload.get("llm_profile_id"),
        model=payload.get("model"),
        skip_llm=bool(payload.get("skip_llm", False)),
        skip_notify=bool(payload.get("skip_notify", False)),
        notify_channels=payload.get("notify_channels"),
        trade_date=payload.get("trade_date"),
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="premarket report generated", progress_current=1, progress_total=1)
    return result

@register_task("report.stock_analysis")
def _report_stock_analysis_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    ts_code = str(payload.get("ts_code") or "").upper()
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before stock analysis", "ts_code": ts_code})
        return {"cancelled": True}
    update_task_progress(task_id, stage=f"generating stock analysis {ts_code}", progress_current=0, progress_total=1)
    result = run_stock_analysis_workflow(
        ts_code=ts_code,
        family_id=payload.get("family_id"),
        user_id=payload.get("user_id"),
        account_id=payload.get("account_id"),
        llm_profile_id=payload.get("llm_profile_id"),
        model=payload.get("model"),
        skip_llm=bool(payload.get("skip_llm", False)),
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage=f"stock analysis generated {ts_code}", progress_current=1, progress_total=1)
    return result

@register_task("report.event_driven")
def _report_event_driven_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    task_checkpoint("report.event_driven.handler.before")
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before event-driven report"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="generating event-driven report", progress_current=0, progress_total=1)
    result = run_event_driven_news_workflow(
        sync_sources=payload.get("sources"),
        limit_per_source=int(payload.get("limit_per_source") or 20),
        news_limit=int(payload.get("news_limit") or 80),
        write_report=bool(payload.get("write_report", True)),
        family_id=payload.get("family_id"),
        user_id=payload.get("user_id"),
        account_id=payload.get("account_id"),
        portfolio_id=payload.get("portfolio_id"),
        include_market_signals=bool(payload.get("include_market_signals", True)),
        validate_market=bool(payload.get("validate_market", True)),
        checkpoint=task_checkpoint,
    )
    task_checkpoint("report.event_driven.handler.after")
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="event-driven report generated", progress_current=1, progress_total=1)
    return result

__all__ = ['_report_premarket_task', '_report_stock_analysis_task', '_report_event_driven_task']
