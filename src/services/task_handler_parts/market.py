from __future__ import annotations

from src.services.task_handler_parts.common import *  # noqa: F403

from src.services.task_handler_parts.registry import register_task
@register_task("market.holding_sync")
def _holding_market_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    portfolio_id = payload.get("portfolio_id")
    account_id = payload.get("account_id")
    start_date = _parse_date(payload.get("start_date"))
    end_date = _parse_date(payload.get("end_date"))
    ts_codes = [
        str(code).strip().upper()
        for code in (payload.get("ts_codes") or [])
        if str(code).strip()
    ]
    if not ts_codes:
        user_id = payload.get("user_id") or payload.get("created_by_user_id")
        if portfolio_id is not None:
            raise ValueError("legacy portfolio_id holding market task scope is retired; use account_id")
        if user_id is not None:
            ts_codes = account_workspace_service.list_position_ts_codes(
                int(user_id),
                int(account_id) if account_id is not None else None,
            )
    result = sync_holding_market_data(
        portfolio_id=portfolio_id,
        account_id=account_id,
        ts_codes=ts_codes,
        start_date=start_date,
        end_date=end_date,
        workers=int(payload.get("workers") or 0) or None,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("market.incremental_sync")
def _market_incremental_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    days_back = int(payload.get("days_back") or 7)
    datasets = payload.get("datasets")
    end_date = _parse_date(payload.get("end_date"))

    def progress(current: int, total: int, stage: str) -> None:
        update_task_progress(
            task_id,
            stage=stage,
            progress_current=current,
            progress_total=total,
        )

    result = run_incremental_sync(
        days_back=days_back,
        datasets=datasets,
        end_date=end_date,
        progress_callback=progress,
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    return _finalize_market_job(task_id, result)

@register_task("market.backfill")
def _market_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = run_backfill_sync(
        years=payload.get("years"),
        datasets=payload.get("datasets"),
        end_date=_parse_date(payload.get("end_date")),
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    return _finalize_market_job(task_id, result)

@register_task("market.repair")
def _market_repair_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = run_repair_sync(
        start_date=_parse_date(payload.get("start_date")),
        end_date=_parse_date(payload.get("end_date")),
        datasets=payload.get("datasets"),
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    return _finalize_market_job(task_id, result)

@register_task("market.adj_factor_backfill")
def _market_adj_factor_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = backfill_adj_factors_for_universe(
        start_date=_parse_date(payload.get("start_date")) or date.today(),
        end_date=_parse_date(payload.get("end_date")),
        ts_codes=payload.get("ts_codes"),
        max_symbols=int(payload.get("max_symbols") or 10000),
        workers=int(payload.get("workers") or 0) or None,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("market.signal_backfill")
def _market_signal_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = run_market_signal_backfill(
        days=int(payload.get("days") or 365),
        max_symbols=int(payload.get("max_symbols") or 500),
        ts_codes=payload.get("ts_codes"),
        include_fund_flow=bool(payload.get("include_fund_flow", True)),
        include_dragon_tiger=bool(payload.get("include_dragon_tiger", True)),
        include_hot_snapshot=bool(payload.get("include_hot_snapshot", False)),
        align_to_quote_history_start=bool(payload.get("align_to_quote_history_start", False)),
        fund_flow_workers=int(payload.get("fund_flow_workers") or config_service.get_system_tushare_parallel_workers()),
        dry_run=bool(payload.get("dry_run", True)),
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("macro.polymarket_sync")
def _macro_polymarket_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before polymarket sync"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="syncing polymarket macro probabilities", progress_current=0, progress_total=1)
    result = run_polymarket_sync(
        category=payload.get("category"),
        limit=int(payload.get("limit") or 100),
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="polymarket macro probabilities synced", progress_current=1, progress_total=1)
    return result

@register_task("factor.snapshot_backfill")
def _factor_snapshot_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = recompute_factor_snapshots_for_universe(
        start_date=_parse_date(payload.get("start_date")),
        end_date=_parse_date(payload.get("end_date")),
        ts_codes=payload.get("ts_codes"),
        max_symbols=int(payload.get("max_symbols") or 10000),
        include_external=bool(payload.get("include_external", False)),
        workers=int(payload.get("workers") or 0) or None,
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
        checkpoint=task_checkpoint,
        task_run_id=task_id,
        chunk_size=int(payload.get("chunk_size") or FACTOR_SNAPSHOT_DEFAULT_CHUNK_SIZE),
        rss_soft_limit_mb=int(
            payload.get("rss_soft_limit_mb") or FACTOR_SNAPSHOT_DEFAULT_RSS_SOFT_LIMIT_MB
        ),
        rss_hard_limit_mb=int(
            payload.get("rss_hard_limit_mb") or FACTOR_SNAPSHOT_DEFAULT_RSS_HARD_LIMIT_MB
        ),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("factor.snapshot_refresh")
def _factor_snapshot_refresh_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """PM-3b 子项1：单股因子快照按需 refresh（/factors stale/miss 异步触发,幂等去重）。"""
    ts_code = str(payload.get("ts_code") or "").upper()
    if not ts_code:
        return {"ok": False, "error": "missing ts_code"}
    return recompute_factor_snapshot_for_code(ts_code)


@register_task("factor.history_backfill")
def _factor_history_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = backfill_factor_history_asof(
        start_date=_parse_date(payload.get("start_date")) or date.today(),
        end_date=_parse_date(payload.get("end_date")),
        ts_codes=payload.get("ts_codes"),
        max_symbols=int(payload.get("max_symbols") or 10000),
        chunk_days=int(payload.get("chunk_days") or FACTOR_HISTORY_DEFAULT_CHUNK_DAYS),
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("market.concept_attribution_sync")
def _market_concept_attribution_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """C-0b 概念板块落库:四源种子集 serial slist(≥1.5s/股)+F10 fallback+TTL 断点续跑。

    几百票 × ≥1.5s ≈ 半小时 → task queue 非内联;ts_codes 可指定(单票/子集复用)。
    """
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before concept attribution sync"})
        return {"cancelled": True}
    from src.services.ops.concept_ingest_service import run_concept_attribution_sync

    update_task_progress(task_id, stage="concept attribution sync", progress_current=0, progress_total=1)
    result = run_concept_attribution_sync(
        ts_codes=payload.get("ts_codes"),
        ttl_days=int(payload.get("ttl_days") or 7),
        hot_days=int(payload.get("hot_days") or 7),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled"):
        mark_task_cancelled(task_id, result=result)  # 断点续跑(TTL 内已入库票下轮跳过)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="concept attribution sync done", progress_current=1, progress_total=1)
    return result


__all__ = ['_holding_market_sync_task', '_market_incremental_sync_task', '_market_backfill_task', '_market_repair_task', '_market_adj_factor_backfill_task', '_market_signal_backfill_task', '_macro_polymarket_sync_task', '_factor_snapshot_backfill_task', '_factor_history_backfill_task', '_market_concept_attribution_sync_task']
