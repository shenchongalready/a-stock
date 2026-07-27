from __future__ import annotations

from src.services.task_handler_parts.common import *  # noqa: F403

from src.services.task_handler_parts.registry import register_task
@register_task("news.provider_backfill")
def _news_provider_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    locks = _acquire_news_provider_backfill_locks(task_id, payload)
    busy_locks = [lock for lock in locks if not lock.acquired]
    if busy_locks:
        update_task_progress(task_id, stage="provider lock active", progress_current=0, progress_total=1)
        return {
            "skipped": True,
            "reason": "provider_lock_active",
            "locks": [
                {
                    "provider": lock.provider,
                    "scope": lock.scope,
                    "remaining_ttl_seconds": lock.remaining_ttl_seconds,
                }
                for lock in busy_locks
            ],
        }
    try:
        result = backfill_news_providers(
            start_date=_parse_date(payload.get("start_date")) or date.today(),
            end_date=_parse_date(payload.get("end_date")),
            sources=payload.get("sources"),
            ts_codes=payload.get("ts_codes"),
            max_symbols=int(payload.get("max_symbols") or 300),
            limit_per_source=int(payload.get("limit_per_source") or 50),
            window_days=int(payload.get("window_days") or NEWS_PROVIDER_DEFAULT_WINDOW_DAYS),
            workers=int(payload.get("workers") or 0) or None,
            task_run_id=task_id,
            progress_callback=_task_progress_callback(task_id),
            cancel_check=lambda: is_task_cancellation_requested(task_id),
        )
        if result.get("cancelled") or is_task_cancellation_requested(task_id):
            mark_task_cancelled(task_id, result=result)
            return {"cancelled": True, "result": result}
        return result
    finally:
        for lock in locks:
            lock.release()

def _acquire_news_provider_backfill_locks(task_id: int, payload: dict[str, Any]) -> list[ProviderLock]:
    raw_sources = payload.get("sources") or ["cninfo", "gdelt"]
    if isinstance(raw_sources, str):
        raw_sources = [raw_sources]
    sources = sorted({str(source).strip().lower() for source in raw_sources if str(source).strip()})
    providers = [source for source in sources if source in {"cninfo", "gdelt"}]
    ttl_seconds = int(payload.get("provider_lock_ttl_seconds") or NEWS_PROVIDER_BACKFILL_LOCK_TTL_SECONDS)
    locks: list[ProviderLock] = []
    for provider in providers:
        lock = acquire_provider_lock(
            provider,
            "news.provider_backfill",
            ttl_seconds=ttl_seconds,
            owner=f"task:{task_id}",
        )
        locks.append(lock)
        if not lock.acquired:
            break
    if any(not lock.acquired for lock in locks):
        for lock in locks:
            if lock.acquired:
                lock.release()
    return locks

@register_task("news.incremental_sync")
def _news_incremental_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    task_checkpoint("news.incremental_sync.handler.before")
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before news sync"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="syncing news", progress_current=0, progress_total=1)
    result = sync_news(
        sources=payload.get("sources"),
        limit_per_source=int(payload.get("limit_per_source") or 20),
        family_id=None,
        user_id=payload.get("user_id"),
        account_id=payload.get("account_id"),
        portfolio_id=None,
        ts_codes=payload.get("ts_codes"),
        days=int(payload.get("days") or 7),
        start_date=payload.get("start_date"),
        end_date=payload.get("end_date"),
        checkpoint=task_checkpoint,
    )
    task_checkpoint("news.incremental_sync.handler.after")
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="news synced", progress_current=1, progress_total=1)
    return result

@register_task("news.event_ingest")
def _news_event_ingest_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    task_checkpoint("news.event_ingest.handler.before")
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before news event ingest"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="ingesting news events", progress_current=0, progress_total=1)
    result = run_event_driven_news_workflow(
        sync_sources=payload.get("sources"),
        limit_per_source=int(payload.get("limit_per_source") or 20),
        news_limit=int(payload.get("news_limit") or 80),
        write_report=bool(payload.get("write_report", False)),
        family_id=None,
        user_id=payload.get("user_id"),
        account_id=payload.get("account_id"),
        portfolio_id=None,
        include_market_signals=bool(payload.get("include_market_signals", True)),
        validate_market=bool(payload.get("validate_market", False)),
        checkpoint=task_checkpoint,
    )
    task_checkpoint("news.event_ingest.handler.after")
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="news events ingested", progress_current=1, progress_total=1)
    return result

@register_task("news.theme_tagging")
def _news_theme_tagging_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before news theme tagging"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="tagging news themes", progress_current=0, progress_total=1)
    result = run_news_theme_tagging(
        limit=int(payload.get("limit") or 200),
        user_id=payload.get("user_id"),
        llm_profile_id=payload.get("llm_profile_id"),
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="news themes tagged", progress_current=1, progress_total=1)
    return result

@register_task("events.narrative_grouping")
def _events_narrative_grouping_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before event narrative grouping"})
        return {"cancelled": True}
    update_task_progress(task_id, stage="grouping event narratives", progress_current=0, progress_total=1)
    result = run_event_narrative_grouping(
        limit=int(payload.get("limit") or 500),
        window_days=int(payload.get("window_days") or 7),
    )
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="event narratives grouped", progress_current=1, progress_total=1)
    return result

@register_task("news.postprocess_backfill")
def _news_postprocess_backfill_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    result = backfill_news_postprocess(
        limit=int(payload.get("limit") or 20000),
        object_limit=(
            int(payload["object_limit"])
            if payload.get("object_limit") is not None
            else None
        ),
        sources=payload.get("sources"),
        start_date=_parse_date(payload.get("start_date")),
        end_date=_parse_date(payload.get("end_date")),
        include_search_vectors=bool(payload.get("include_search_vectors", True)),
        include_versions=bool(payload.get("include_versions", True)),
        include_object_refs=bool(payload.get("include_object_refs", True)),
        include_raw_json=bool(payload.get("include_raw_json", True)),
        include_web_snapshot=bool(payload.get("include_web_snapshot", True)),
        object_workers=int(payload["object_workers"]) if payload.get("object_workers") is not None else None,
        run_until_empty=bool(payload.get("run_until_empty", True)),
        max_rounds=int(payload.get("max_rounds") or 200),
        progress_callback=_task_progress_callback(task_id),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if result.get("cancelled") or is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result=result)
        return {"cancelled": True, "result": result}
    return result

@register_task("news.targeted_fetch")
def _news_targeted_fetch_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """A-3 定向新闻:候选池∪持仓(全体用户并集·洞一)per-ts_code 定向拉 → targeted_fetch 0.92 入库。

    走东财 Part B 节流(≥1s/票)·全量分钟级 → task queue 非内联;ts_codes 可指定(洞三单票场景亦可复用)。
    """
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before targeted news fetch"})
        return {"cancelled": True}
    from src.services.news.targeted_news_service import sync_targeted_news

    update_task_progress(task_id, stage="targeted news fetch", progress_current=0, progress_total=1)
    result = sync_targeted_news(
        ts_codes=payload.get("ts_codes"),
        limit_per_code=int(payload.get("limit_per_code") or 20),
    )
    update_task_progress(task_id, stage="targeted news fetch done", progress_current=1, progress_total=1)
    return result


@register_task("news.investor_qa_sync")
def _news_investor_qa_sync_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """C-1d 互动易问答:映射在册 .SZ 成员票 2-step 拉取(≥1s serial)+ LLM 确认挂 0.8。

    几百票 × ≥1s ≈ 十几分钟 → task queue 非内联;ts_codes 可指定(单票/子集复用)。
    """
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before investor qa sync"})
        return {"cancelled": True}
    from src.services.ops.investor_qa_service import run_investor_qa_scan

    update_task_progress(task_id, stage="investor qa sync", progress_current=0, progress_total=1)
    result = run_investor_qa_scan(
        ts_codes=payload.get("ts_codes"),
        cancel_check=lambda: is_task_cancellation_requested(task_id),
    )
    if (result.get("fetch") or {}).get("cancelled"):
        mark_task_cancelled(task_id, result=result)  # 增量锚在·下轮续拉
        return {"cancelled": True, "result": result}
    update_task_progress(task_id, stage="investor qa sync done", progress_current=1, progress_total=1)
    return result


@register_task("news.entity_disambiguation")
def _news_entity_disambiguation_task(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    """A-1 每日 LLM 消歧:预算 500/日、⑦ 预算内先回扫近 3 天 ambiguous_unresolved 存量再消化新量。"""
    if is_task_cancellation_requested(task_id):
        mark_task_cancelled(task_id, result={"reason": "cancelled before entity disambiguation"})
        return {"cancelled": True}
    from src.services.news.news_entity_linking_service import run_entity_disambiguation_db

    update_task_progress(task_id, stage="entity disambiguation", progress_current=0, progress_total=1)
    result = run_entity_disambiguation_db(
        daily_budget=int(payload.get("daily_budget") or 500),
        llm_profile_id=payload.get("llm_profile_id"),
    )
    update_task_progress(task_id, stage="entity disambiguation done", progress_current=1, progress_total=1)
    return result

__all__ = ['_news_provider_backfill_task', '_acquire_news_provider_backfill_locks', '_news_incremental_sync_task', '_news_event_ingest_task', '_news_theme_tagging_task', '_events_narrative_grouping_task', '_news_postprocess_backfill_task', '_news_targeted_fetch_task', '_news_investor_qa_sync_task', '_news_entity_disambiguation_task']
