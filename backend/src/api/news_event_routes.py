from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src.api.auth_dependencies import admin_user, current_user
from src.domain.schemas import (
    EventDrivenWorkflowRequest,
    EventExtractionBackfillRequest,
    EventMarketSignalSyncRequest,
    EventMarketSignalBackfillRequest,
    EventValidationBackfillRequest,
    NewsPostprocessBackfillRequest,
    NewsSyncRequest,
)
from src.api.response_models import (
    ApiEnvelope,
    EventChainsResponse,
    EventImpactRow,
    HistoricalBackfillResult,
    NewsHoldingsResult,
    NewsRow,
    NewsSearchResponse,
    NewsSyncResult,
    TaskRunEnqueueResponse,
)
from src.infrastructure.responses import success_response
from src.services.account import account_workspace_service
from src.services.ops.auth_service import CurrentUser
from src.infrastructure.task_queue import enqueue_task_run
from src.services.ops.historical_research_service import (
    backfill_event_validation_history,
    backfill_historical_market_signals,
)
from src.services.event_query_service import list_event_impacts as list_event_impacts_pg
from src.services.event.event_narrative_service import list_event_chains
from src.services.market.market_validator_service import validate_event_impacts
from src.services.news_service import (
    list_holding_related_news,
    list_news,
    sync_news,
)
from src.services.news.news_theme_service import enqueue_news_theme_tagging
from src.services.ops import config_service
from src.services.news.news_search_service import search_news_articles, set_user_news_state
from src.services.providers.object_storage_service import list_visible_news_object_refs
from src.services.ops.watchlist_service import list_watchlist_ts_codes
from src.services.event.signal_event_service import sync_market_signal_events
from src.services.data_sync.task_run_service import create_task_run, get_task_run, mark_task_failed, task_run_should_dispatch
from src.utils.coercion import parse_json

router = APIRouter()

class NewsStateUpdateRequest(BaseModel):
    read: bool | None = None
    bookmarked: bool | None = None
    hidden: bool | None = None
    note: str | None = None

class NewsThemeTagBackfillRequest(BaseModel):
    limit: int = Field(default=200, ge=1, le=2000)
    llm_profile_id: int | None = None
    idempotency_key: str | None = None

def _enqueue_event_task(
    *,
    task_type: str,
    payload: dict,
    idempotency_key: str | None,
    queued_message: str,
    existing_message: str,
    max_retries: int = 0,
    timeout_seconds: int | None = None,
    created_by_user_id: int | None = None,
    account_id: int | None = None,
):
    task = create_task_run(
        task_type=task_type,
        payload=payload,
        idempotency_key=idempotency_key,
        max_retries=max_retries,
        retry_delay_seconds=60,
        timeout_seconds=timeout_seconds,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
    )
    dispatch = None
    if task_run_should_dispatch(task):
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(
                int(task["id"]),
                error_code="DISPATCH_FAILED",
                error_summary=str(exc),
            )
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message=queued_message if dispatch else existing_message,
    )

def _reject_legacy_scope(family_id: int | None = None, portfolio_id: int | None = None) -> None:
    if family_id is not None or portfolio_id is not None:
        raise HTTPException(
            status_code=410,
            detail="legacy Family/Portfolio event scope is retired; use account_id",
        )

def _source_tier_from_priority(priority: object) -> str:
    try:
        value = int(priority or 0)
    except (TypeError, ValueError):
        value = 0
    if value >= 100:
        return "announcement"
    if value >= 80:
        return "stock_news"
    if value >= 68:
        return "market_signal"
    if value >= 60:
        return "hot_list"
    if value >= 35:
        return "global_news"
    if value >= 20:
        return "manual"
    return "unknown"

def _format_event_row(row: dict) -> dict:
    return {
        **row,
        "id": row.get("event_id"),
        "title": row.get("event_title"),
        "summary": row.get("event_summary"),
        "severity": row.get("event_level"),
        "confidence_score": row.get("final_confidence"),
        "status": "active",
        "occurred_at": row.get("event_time"),
        "first_seen_at": row.get("created_at"),
        "affected_topics": parse_json(row.get("affected_topics"), []),
        "affected_industries": parse_json(
            row.get("affected_industries"),
            [],
        ),
        "confidence_breakdown": parse_json(
            row.get("confidence_breakdown"),
            {},
        ),
        "source_priority": row.get("source_priority"),
        "source_tier": row.get("source_tier")
        or _source_tier_from_priority(row.get("source_priority")),
        "sources": row.get("sources"),
    }

def _format_event_impact_row(row: dict) -> dict:
    market_validation = parse_json(row.get("market_validation"), {})
    status = (
        market_validation.get("status")
        if isinstance(market_validation, dict)
        else None
    )
    return {
        **row,
        "confidence_score": row.get("final_confidence"),
        "rationale": row.get("reasoning"),
        "status": status or "active",
        "event_summary": row.get("event_summary"),
        "occurred_at": row.get("event_time"),
        "market_validation": market_validation,
        "source_priority": row.get("source_priority"),
        "source_tier": row.get("source_tier")
        or _source_tier_from_priority(row.get("source_priority")),
        "sources": row.get("sources"),
    }

@router.post("/news/sync", tags=["news"], responses={200: {"model": ApiEnvelope[NewsSyncResult]}})
def sync_news_api(payload: NewsSyncRequest, user: CurrentUser = Depends(current_user)):
    task_payload = _build_news_sync_task_payload(payload, user)
    return success_response(
        data=sync_news(
            sources=task_payload["sources"],
            limit_per_source=task_payload["limit_per_source"],
            family_id=None,
            user_id=user.id,
            account_id=task_payload["account_id"],
            portfolio_id=None,
            ts_codes=task_payload["ts_codes"],
            days=task_payload["days"],
        ),
        message="news synced",
    )

@router.post("/news/sync/async", tags=["news"])
def sync_news_async_api(payload: NewsSyncRequest, user: CurrentUser = Depends(current_user)):
    task_payload = _build_news_sync_task_payload(payload, user)
    return _enqueue_event_task(
        task_type="news.incremental_sync",
        payload=task_payload,
        idempotency_key=payload.idempotency_key,
        queued_message="news sync queued",
        existing_message="news sync task exists",
        max_retries=1,
        timeout_seconds=1800,
        created_by_user_id=user.id,
        account_id=task_payload["account_id"],
    )

@router.post("/news/postprocess/backfill/async", tags=["news"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def news_postprocess_backfill_async_api(
    payload: NewsPostprocessBackfillRequest,
    user: CurrentUser = Depends(admin_user),
):
    task_payload = {
        "sources": payload.sources,
        "start_date": payload.start_date.isoformat() if payload.start_date else None,
        "end_date": payload.end_date.isoformat() if payload.end_date else None,
        "limit": payload.limit,
        "object_limit": payload.object_limit,
        "object_workers": payload.object_workers,
        "run_until_empty": payload.run_until_empty,
        "max_rounds": payload.max_rounds,
        "include_search_vectors": payload.include_search_vectors,
        "include_versions": payload.include_versions,
        "include_object_refs": payload.include_object_refs,
        "include_raw_json": payload.include_raw_json,
        "include_web_snapshot": payload.include_web_snapshot,
    }
    return _enqueue_event_task(
        task_type="news.postprocess_backfill",
        payload=task_payload,
        idempotency_key=payload.idempotency_key,
        queued_message="news postprocess backfill queued",
        existing_message="news postprocess backfill task exists",
        max_retries=1,
        timeout_seconds=24 * 60 * 60,
        created_by_user_id=user.id,
    )

def _build_news_sync_task_payload(payload: NewsSyncRequest, user: CurrentUser) -> dict:
    _reject_legacy_scope(family_id=payload.family_id, portfolio_id=payload.portfolio_id)
    ts_codes = [code.strip().upper() for code in (payload.ts_codes or []) if code and code.strip()]
    try:
        if payload.account_id is not None or payload.portfolio_id is None:
            if payload.account_id is not None:
                account_workspace_service.assert_account_owned(user.id, payload.account_id)
            scoped_codes = [
                *account_workspace_service.list_position_ts_codes(user.id, payload.account_id),
                *list_watchlist_ts_codes(user_id=user.id, account_id=payload.account_id),
            ]
            ts_codes = sorted({*ts_codes, *scoped_codes})
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "sources": payload.sources,
        "limit_per_source": payload.limit_per_source,
        "family_id": None,
        "user_id": user.id,
        "account_id": payload.account_id,
        "portfolio_id": None,
        "ts_codes": ts_codes,
        "days": payload.days,
    }

@router.get("/news", tags=["news"], responses={200: {"model": ApiEnvelope[list[NewsRow]]}})
def list_news_api(
    limit: int = Query(default=50, ge=1, le=500),
    source: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    impact_level: str | None = Query(default=None),
    ts_code: str | None = Query(default=None),
    news_type: str | None = Query(
        default=None,
        description=(
            "按类型过滤：telegraph(电报) / stock(个股) / "
            "global(全球) / other"
        ),
    ),
    theme: str | None = Query(default=None, description="按主题 slug 过滤"),
    match_method: str | None = Query(default=None, description="按链接通道过滤(如 targeted_fetch=定向新闻流·K-5)"),
):
    try:
        data = list_news(
            limit=limit,
            source=source,
            sentiment=sentiment,
            impact_level=impact_level,
            news_type=news_type,
            ts_code=ts_code,
            theme=theme,
            match_method=match_method,
        )
    except ValueError as exc:
        # K45-F2:theme×match_method 组合显式 400(原静默吞参)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(data=data)

@router.post("/news/theme-tags/backfill/async", tags=["news"])
def news_theme_tags_backfill_async_api(
    payload: NewsThemeTagBackfillRequest,
    user: CurrentUser = Depends(admin_user),
):
    try:
        config_service.assert_llm_profile_usable(user.id, payload.llm_profile_id)
        result = enqueue_news_theme_tagging(
            user_id=user.id,
            limit=payload.limit,
            llm_profile_id=payload.llm_profile_id,
            idempotency_key=payload.idempotency_key,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(data=result, message="news theme tagging queued")

@router.get("/news/search", tags=["news"], responses={200: {"model": ApiEnvelope[NewsSearchResponse]}})
def search_news_api(
    q: str | None = Query(default=None, description="全文/模糊搜索关键词"),
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    source: str | None = Query(default=None),
    sentiment: str | None = Query(default=None),
    impact_level: str | None = Query(default=None),
    ts_code: str | None = Query(default=None),
    news_type: str | None = Query(default=None),
    include_hidden: bool = Query(default=False),
    user: CurrentUser = Depends(current_user),
):
    try:
        data = search_news_articles(
            user_id=user.id,
            query=q,
            cursor=cursor,
            limit=limit,
            source=source,
            sentiment=sentiment,
            impact_level=impact_level,
            ts_code=ts_code,
            news_type=news_type,
            include_hidden=include_hidden,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(data=data)

@router.get("/news/{news_id}/object-refs", tags=["news"])
def list_news_object_refs_api(
    news_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    user: CurrentUser = Depends(current_user),
):
    _ = user
    return success_response(data=list_visible_news_object_refs(news_id=news_id, limit=limit))

@router.post("/news/{news_id}/state", tags=["news"])
def update_news_state_api(
    news_id: int,
    payload: NewsStateUpdateRequest,
    user: CurrentUser = Depends(current_user),
):
    try:
        state = set_user_news_state(
            user_id=user.id,
            news_id=news_id,
            read=payload.read,
            bookmarked=payload.bookmarked,
            hidden=payload.hidden,
            note=payload.note,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(data=state, message="news state updated")

@router.get("/news/holdings", tags=["news"], responses={200: {"model": ApiEnvelope[NewsHoldingsResult]}})
def list_holding_related_news_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_scope(portfolio_id=portfolio_id)
    try:
        ts_codes = account_workspace_service.list_position_ts_codes(user.id, account_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=list_holding_related_news(
            portfolio_id=portfolio_id,
            account_id=account_id,
            ts_codes=ts_codes,
            limit=limit,
        )
    )

@router.post("/workflows/event-driven-report/async", tags=["workflows"])
def event_driven_report_async_api(
    payload: EventDrivenWorkflowRequest | None = None,
    user: CurrentUser = Depends(current_user),
):
    options = payload or EventDrivenWorkflowRequest()
    _reject_legacy_scope(family_id=options.family_id, portfolio_id=options.portfolio_id)
    if options.account_id is not None:
        try:
            account_workspace_service.assert_account_owned(user.id, options.account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _enqueue_event_task(
        task_type="report.event_driven",
        payload={
            "sources": options.sources,
            "limit_per_source": options.limit_per_source,
            "news_limit": options.news_limit,
            "write_report": options.write_report,
            "family_id": None,
            "user_id": user.id,
            "account_id": options.account_id,
            "portfolio_id": None,
            "include_market_signals": options.include_market_signals,
            "validate_market": options.validate_market,
        },
        idempotency_key=options.idempotency_key,
        queued_message="event-driven report queued",
        existing_message="event-driven report task exists",
        max_retries=1,
        timeout_seconds=1800,
        created_by_user_id=user.id,
        account_id=options.account_id,
    )

@router.post("/events/sync-market-signals", tags=["events"])
def sync_market_signal_events_api(
    family_id: int | None = Query(default=None),
    user_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    ts_codes: str | None = Query(
        default=None,
        description="comma separated ts_codes",
    ),
    limit: int = Query(default=20, ge=1, le=50),
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_scope(family_id=family_id, portfolio_id=portfolio_id)
    try:
        if account_id is not None:
            account_workspace_service.assert_account_owned(user.id, account_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    codes = [
        code.strip().upper()
        for code in (ts_codes or "").split(",")
        if code.strip()
    ] or None
    return success_response(
        data=sync_market_signal_events(
            user_id=user.id,
            account_id=account_id,
            ts_codes=codes,
            limit=limit,
        ),
        message="market signals synced into events",
    )

@router.post("/events/sync-market-signals/async", tags=["events"])
def sync_market_signal_events_async_api(
    payload: EventMarketSignalSyncRequest,
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_scope(family_id=payload.family_id, portfolio_id=payload.portfolio_id)
    try:
        if payload.account_id is not None:
            account_workspace_service.assert_account_owned(user.id, payload.account_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _enqueue_event_task(
        task_type="event.market_signal_sync",
        payload={
            "family_id": None,
            "user_id": user.id,
            "account_id": payload.account_id,
            "portfolio_id": None,
            "ts_codes": payload.ts_codes,
            "include_hot": payload.include_hot,
            "include_dragon_tiger": payload.include_dragon_tiger,
            "include_industry_fund_flow": payload.include_industry_fund_flow,
            "include_stock_fund_flow": payload.include_stock_fund_flow,
            "include_capital_layer": payload.include_capital_layer,
            "limit": payload.limit,
        },
        idempotency_key=payload.idempotency_key,
        queued_message="market signal sync queued",
        existing_message="market signal sync task exists",
        max_retries=1,
        timeout_seconds=900,
        created_by_user_id=user.id,
        account_id=payload.account_id,
    )

@router.post("/events/validate-market", tags=["events"])
def validate_event_impacts_api(
    limit: int = Query(default=500, ge=1, le=5000),
    force: bool = Query(default=False),
):
    return success_response(
        data=validate_event_impacts(limit=limit, force=force),
        message="event market validation completed",
    )

@router.post("/events/backfill-validation-history", tags=["events"], responses={200: {"model": ApiEnvelope[HistoricalBackfillResult]}})
def backfill_event_validation_history_api(
    days: int = Query(default=365, ge=30, le=1825),
    limit: int = Query(default=2000, ge=100, le=20000),
    max_symbols: int = Query(default=80, ge=1, le=500),
    sync_quotes: bool = Query(default=True),
    force: bool = Query(default=False),
):
    return success_response(
        data=backfill_event_validation_history(
            days=days,
            limit=limit,
            max_symbols=max_symbols,
            sync_quotes=sync_quotes,
            force=force,
        ),
        message="historical event validation backfilled",
    )

@router.post("/events/backfill-validation-history/async", tags=["events"])
def backfill_event_validation_history_async_api(payload: EventValidationBackfillRequest):
    return _enqueue_event_task(
        task_type="event.validation_backfill",
        payload={
            "days": payload.days,
            "limit": payload.limit,
            "max_symbols": payload.max_symbols,
            "sync_quotes": payload.sync_quotes,
            "force": payload.force,
        },
        idempotency_key=payload.idempotency_key,
        queued_message="historical event validation backfill queued",
        existing_message="historical event validation task exists",
    )

@router.post("/events/backfill-extraction-history/async", tags=["events"])
def backfill_event_extraction_history_async_api(payload: EventExtractionBackfillRequest):
    return _enqueue_event_task(
        task_type="event.extraction_backfill",
        payload={
            "sources": payload.sources,
            "start_date": payload.start_date.isoformat() if payload.start_date else None,
            "end_date": payload.end_date.isoformat() if payload.end_date else None,
            "limit": payload.limit,
            "batch_size": payload.batch_size,
            "workers": payload.workers,
            "run_until_empty": payload.run_until_empty,
            "max_rounds": payload.max_rounds,
        },
        idempotency_key=payload.idempotency_key,
        queued_message="historical event extraction backfill queued",
        existing_message="historical event extraction task exists",
        timeout_seconds=24 * 60 * 60,
    )

@router.post("/events/backfill-market-signals", tags=["events"], responses={200: {"model": ApiEnvelope[HistoricalBackfillResult]}})
def backfill_historical_market_signals_api(
    days: int = Query(default=120, ge=5, le=1095),
    family_id: int | None = Query(default=None),
    user_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    ts_codes: str | None = Query(
        default=None,
        description="comma separated ts_codes",
    ),
    include_hot: bool = Query(default=True),
    include_dragon_tiger: bool = Query(default=True),
    include_moneyflow: bool = Query(default=True),
    limit: int = Query(default=200, ge=20, le=3000),
    max_symbols: int = Query(default=40, ge=1, le=300),
    validate_market: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_scope(family_id=family_id, portfolio_id=portfolio_id)
    try:
        if account_id is not None:
            account_workspace_service.assert_account_owned(user.id, account_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    codes = [
        code.strip().upper()
        for code in (ts_codes or "").split(",")
        if code.strip()
    ] or None
    return success_response(
        data=backfill_historical_market_signals(
            days=days,
            user_id=user.id,
            account_id=account_id,
            ts_codes=codes,
            include_hot=include_hot,
            include_dragon_tiger=include_dragon_tiger,
            include_moneyflow=include_moneyflow,
            limit=limit,
            max_symbols=max_symbols,
            validate_market=validate_market,
        ),
        message="historical market signals backfilled into events",
    )

@router.post("/events/backfill-market-signals/async", tags=["events"])
def backfill_historical_market_signals_async_api(
    payload: EventMarketSignalBackfillRequest,
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_scope(family_id=payload.family_id, portfolio_id=payload.portfolio_id)
    try:
        if payload.account_id is not None:
            account_workspace_service.assert_account_owned(user.id, payload.account_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    codes = [
        code.strip().upper()
        for code in (payload.ts_codes or [])
        if code.strip()
    ] or None
    return _enqueue_event_task(
        task_type="event.market_signal_backfill",
        payload={
            "days": payload.days,
            "family_id": None,
            "user_id": user.id,
            "account_id": payload.account_id,
            "portfolio_id": None,
            "ts_codes": codes,
            "include_hot": payload.include_hot,
            "include_dragon_tiger": payload.include_dragon_tiger,
            "include_moneyflow": payload.include_moneyflow,
            "limit": payload.limit,
            "max_symbols": payload.max_symbols,
            "validate_market": payload.validate_market,
        },
        idempotency_key=payload.idempotency_key,
        queued_message="historical market signal backfill queued",
        existing_message="historical market signal task exists",
        created_by_user_id=user.id,
        account_id=payload.account_id,
    )

@router.get("/events/impacts", tags=["events"], responses={200: {"model": ApiEnvelope[list[EventImpactRow]]}})
def list_event_impacts_api(
    ts_code: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
):
    return success_response(
        data=[_format_event_impact_row(row) for row in list_event_impacts_pg(ts_code=ts_code, limit=limit)]
    )

@router.get("/events/chains", tags=["events"], responses={200: {"model": ApiEnvelope[EventChainsResponse]}})
def list_event_chains_api(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    ts_code: str | None = Query(default=None),
    theme: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None, ge=0, le=1),
):
    return success_response(
        data=list_event_chains(
            limit=limit,
            offset=offset,
            ts_code=ts_code,
            theme=theme,
            min_confidence=min_confidence,
        )
    )

@router.get("/events/by-stock/{ts_code}", tags=["events"], responses={200: {"model": ApiEnvelope[list[EventImpactRow]]}})
def list_stock_events_api(
    ts_code: str,
    limit: int = Query(default=50, ge=1, le=200),
):
    return success_response(
        data=[_format_event_impact_row(row) for row in list_event_impacts_pg(ts_code=ts_code.upper(), limit=limit)]
    )
