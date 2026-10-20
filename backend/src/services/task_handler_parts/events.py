from __future__ import annotations

from src.services.data_sync.task_outcome_service import ChildTaskFailed, classify_child_result
from src.services.task_handler_parts.common import *  # noqa: F403

from src.services.task_handler_parts.registry import register_task


@register_task("fundamental.incremental_sync")
def _fundamental_incremental_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    sync_mode = str(payload.get("sync_mode") or "vip_ann_date")
    if sync_mode == "vip_ann_date":
        result = run_fundamental_vip_ann_date_sync(
            ann_date=_parse_date(payload.get("ann_date")),
            start_ann_date=_parse_date(payload.get("start_ann_date")),
            end_ann_date=_parse_date(payload.get("end_ann_date")),
            include_financial_indicator=bool(payload.get("include_financial_indicator", True)),
            include_income=bool(payload.get("include_income", True)),
            include_balance=bool(payload.get("include_balance", True)),
            include_cashflow=bool(payload.get("include_cashflow", True)),
            workers=int(payload.get("workers") or 0) or None,
            task_run_id=task_id,
            progress_callback=_task_progress_callback(task_id),
            cancel_check=lambda: is_task_cancellation_requested(task_id),
        )
    else:
        result = run_fundamental_incremental_sync(
            ts_codes=payload.get("ts_codes"),
            user_id=payload.get("user_id"),
            account_id=payload.get("account_id"),
            max_symbols=int(payload.get("max_symbols") or 300),
            stale_days=int(payload.get("stale_days") or 220),
            lookback_days=int(payload.get("lookback_days") or 460),
            force=bool(payload.get("force", False)),
            include_financial_indicator=bool(payload.get("include_financial_indicator", True)),
            include_income=bool(payload.get("include_income", True)),
            include_balance=bool(payload.get("include_balance", True)),
            include_cashflow=bool(payload.get("include_cashflow", True)),
            workers=int(payload.get("workers") or 0) or None,
            task_run_id=task_id,
            progress_callback=_task_progress_callback(task_id),
            cancel_check=lambda: is_task_cancellation_requested(task_id),
        )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    outcome = classify_child_result(
        result,
        task_id=task_id,
        parent_task_type="fundamental.incremental_sync",
        child_task_type="fundamental.incremental_sync.result",
    )
    if outcome.failed:
        raise ChildTaskFailed(outcome, failed_count=result.get("failed_count") or 1)
    return result

@register_task("fundamental.gap_backfill")
def _fundamental_gap_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = run_fundamental_gap_backfill(
        workers=int(payload.get("workers") or 0) or None,
        max_units=int(payload["max_units"]) if payload.get("max_units") is not None else None,
        task_run_id=task_id,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("announcement.insights_backfill")
def _announcement_insights_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = backfill_announcement_insights(
        ts_code=payload.get("ts_code"),
        limit=int(payload.get("limit") or 5000),
        workers=int(payload.get("workers") or 8),
        parse_mode=str(payload.get("parse_mode") or "light_first"),
        full_pdf_policy=str(payload.get("full_pdf_policy") or "high_value_only"),
        min_full_score=int(payload.get("min_full_score") or 70),
        recent_days=int(payload.get("recent_days") or 90),
        run_until_empty=bool(payload.get("run_until_empty", True)),
        max_rounds=int(payload.get("max_rounds") or 200),
        task_run_id=task_id,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("announcement.full_upgrade")
def _announcement_full_upgrade_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = upgrade_high_value_announcement_full_insights(
        limit=int(payload.get("limit") or 200),
        workers=int(payload.get("workers") or 4),
        min_full_score=int(payload.get("min_full_score") or 90),
        recent_days=int(payload.get("recent_days") or 90),
        task_run_id=task_id,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("research.pdf_analysis")
def _research_pdf_analysis_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = analyze_research_pdf(
        str(payload.get("info_code") or ""),
        max_pages=int(payload.get("max_pages") or 12),
        max_chars=int(payload.get("max_chars") or 30_000),
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
        require_archive=True,
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("event.validation_backfill")
def _event_validation_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    task_checkpoint("event.postmarket.validation.handler.before")
    result = backfill_event_validation_history(
        days=int(payload.get("days") or 365),
        limit=int(payload.get("limit") or 2000),
        max_symbols=int(payload.get("max_symbols") or 80),
        sync_quotes=bool(payload.get("sync_quotes", True)),
        force=bool(payload.get("force", False)),
        workers=int(payload.get("workers") or 0) or None,
        task_run_id=task_id,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
        checkpoint=task_checkpoint,
    )
    task_checkpoint("event.postmarket.validation.handler.after")
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("event.extraction_backfill")
def _event_extraction_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = backfill_event_extraction_history(
        sources=payload.get("sources"),
        start_date=_parse_date(payload.get("start_date")),
        end_date=_parse_date(payload.get("end_date")),
        limit=int(payload.get("limit") or 5000),
        batch_size=int(payload.get("batch_size") or 500),
        workers=int(payload.get("workers") or 0) or None,
        run_until_empty=bool(payload.get("run_until_empty", True)),
        max_rounds=int(payload.get("max_rounds") or 200),
        task_run_id=task_id,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("event.market_signal_backfill")
def _event_market_signal_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = backfill_historical_market_signals(
        days=int(payload.get("days") or 120),
        family_id=payload.get("family_id"),
        user_id=payload.get("user_id"),
        account_id=payload.get("account_id"),
        portfolio_id=payload.get("portfolio_id"),
        ts_codes=payload.get("ts_codes"),
        include_hot=bool(payload.get("include_hot", True)),
        include_dragon_tiger=bool(payload.get("include_dragon_tiger", True)),
        include_moneyflow=bool(payload.get("include_moneyflow", True)),
        limit=int(payload.get("limit") or 200),
        max_symbols=int(payload.get("max_symbols") or 40),
        validate_market=bool(payload.get("validate_market", True)),
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("event.market_signal_sync")
def _event_market_signal_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before market signal sync"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="syncing market signal events", progress_current=0, progress_total=1)
    result = sync_market_signal_events(
        include_hot=bool(payload.get("include_hot", True)),
        include_dragon_tiger=bool(payload.get("include_dragon_tiger", False)),
        include_industry_fund_flow=bool(payload.get("include_industry_fund_flow", True)),
        include_stock_fund_flow=bool(payload.get("include_stock_fund_flow", False)),
        include_capital_layer=bool(payload.get("include_capital_layer", False)),
        ts_codes=payload.get("ts_codes"),
        account_id=payload.get("account_id"),
        portfolio_id=payload.get("portfolio_id"),
        family_id=payload.get("family_id"),
        user_id=payload.get("user_id"),
        limit=int(payload.get("limit") or 30),
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="market signal events synced", progress_current=1, progress_total=1)
    return result

@register_task("market.regime_snapshot")
def _market_regime_snapshot_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before market regime snapshot"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="market regime snapshot", progress_current=0, progress_total=1)
    result = refresh_market_regime_snapshot(
        force_refresh=bool(payload.get("force_refresh", True)),
        checkpoint=task_checkpoint,
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="market regime snapshot done", progress_current=1, progress_total=1)
    snapshot = result.get("snapshot") or {}
    sample_count = int(snapshot.get("sample_count") or 0)
    return {
        "latest_trade_date": result.get("latest_trade_date"),
        "query_mode": result.get("query_mode"),
        "snapshot": snapshot,
        "market_phase": result.get("market_phase"),
        "market_label": result.get("market_label"),
        "style_tilts": result.get("style_tilts"),
        "required_artifacts": {
            "market_regime_samples": {
                "present": sample_count > 0,
                "actual": sample_count,
                "minimum": 1,
            },
        },
    }

__all__ = ['_fundamental_incremental_sync_task', '_fundamental_gap_backfill_task', '_announcement_insights_backfill_task', '_announcement_full_upgrade_task', '_research_pdf_analysis_task', '_event_validation_backfill_task', '_event_extraction_backfill_task', '_event_market_signal_backfill_task', '_event_market_signal_sync_task', '_market_regime_snapshot_task']
