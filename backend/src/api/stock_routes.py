from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth_dependencies import current_user
from src.domain.schemas import (
    StockAnalysisWorkflowRequest,
    WatchlistBatchAddRequest,
    WatchlistPatchRequest,
    WatchlistUpsertRequest,
)
from src.infrastructure.llm_client import LLMClientError
from src.api.response_models import (
    AdjFactorRow,
    ApiEnvelope,
    DailyQuoteRow,
    FinancialIndicatorRow,
    StockAnalysisResult,
    StockSearchHit,
    TaskRunEnqueueResponse,
    WatchlistBatchAddResult,
    WatchlistRow,
)
from src.infrastructure.responses import success_response
from src.infrastructure.task_queue import enqueue_task_run
from src.services.account.account_workspace_service import assert_account_owned
from src.services.ops.auth_service import CurrentUser
from src.services.ops import config_service
from src.services.market.market_data_service import (
    list_adj_factors,
    list_daily_basic,
    list_daily_quotes,
    list_financial_indicators,
)
from src.services.stock.stock_metadata_service import get_stock_metadata, search_stock_metadata
from src.services.data_sync.task_run_service import create_task_run, get_task_run, mark_task_failed, task_run_should_dispatch
from src.services.ops.watchlist_service import (
    batch_add_watchlist_items,
    list_watchlist,
    patch_watchlist_item,
    remove_watchlist_item,
    upsert_watchlist_item,
)
from src.workflows.stock_analysis_workflow import run_stock_analysis_workflow


router = APIRouter()


def _enqueue_stock_analysis_task(
    *,
    payload: StockAnalysisWorkflowRequest,
    ts_code: str,
    user: CurrentUser,
):
    normalized_ts_code = ts_code.strip().upper()
    if not normalized_ts_code:
        raise HTTPException(status_code=400, detail="ts_code is empty")
    if payload.account_id is not None:
        try:
            assert_account_owned(user.id, payload.account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    try:
        config_service.assert_llm_profile_usable(user.id, payload.llm_profile_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    task = create_task_run(
        task_type="report.stock_analysis",
        payload={
            "ts_code": normalized_ts_code,
            "family_id": user.id,
            "user_id": user.id,
            "account_id": payload.account_id,
            "llm_profile_id": payload.llm_profile_id,
            "model": payload.model,
            "skip_llm": payload.skip_llm,
        },
        idempotency_key=(
            f"user:{user.id}:{payload.idempotency_key}"
            if payload.idempotency_key
            else None
        ),
        created_by_user_id=user.id,
        account_id=payload.account_id,
        max_retries=1,
        retry_delay_seconds=60,
        timeout_seconds=1800,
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
    # B-4 ③:研判已派活 → VERIFYING(「已派活勿重复」互斥标记·best-effort·失败不回退不打挂)
    from src.services.watchlist_stage_service import advance_stage_safely

    advance_stage_safely(user.id, normalized_ts_code, "VERIFYING", hook="analysis_enqueue")
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message="stock analysis queued" if dispatch else "stock analysis task exists",
    )


@router.get("/stocks/search", tags=["stocks"], responses={200: {"model": ApiEnvelope[list[StockSearchHit]]}})
def search_stocks_api(
    q: str = Query(default="", description="code, symbol, Chinese name, industry or alias fuzzy match"),
    limit: int = Query(default=20, ge=1, le=100),
):
    return success_response(data=search_stock_metadata(q, limit=limit))


@router.get("/stocks/{ts_code}", tags=["stocks"])
def get_stock_basic_api(ts_code: str):
    stock = get_stock_metadata(ts_code)
    if stock is None:
        raise HTTPException(status_code=404, detail="stock metadata not found in PostgreSQL")
    return success_response(data=stock)


@router.get("/stocks/{ts_code}/daily-quotes", tags=["stocks"], responses={200: {"model": ApiEnvelope[list[DailyQuoteRow]]}})
def list_daily_quotes_api(ts_code: str, limit: int = Query(default=30, ge=1, le=500)):
    return success_response(data=list_daily_quotes(ts_code=ts_code, limit=limit))


@router.get("/stocks/{ts_code}/daily-basic", tags=["stocks"])
def list_daily_basic_api(ts_code: str, limit: int = Query(default=30, ge=1, le=500)):
    return success_response(data=list_daily_basic(ts_code=ts_code, limit=limit))


@router.get("/stocks/{ts_code}/adj-factors", tags=["stocks"], responses={200: {"model": ApiEnvelope[list[AdjFactorRow]]}})
def list_adj_factors_api(ts_code: str, limit: int = Query(default=30, ge=1, le=500)):
    return success_response(data=list_adj_factors(ts_code=ts_code, limit=limit))


@router.get("/stocks/{ts_code}/financial-indicators", tags=["stocks"], responses={200: {"model": ApiEnvelope[list[FinancialIndicatorRow]]}})
def list_financial_indicators_api(
    ts_code: str,
    limit: int = Query(default=12, ge=1, le=100),
):
    return success_response(data=list_financial_indicators(ts_code=ts_code, limit=limit))


@router.get("/watchlist", tags=["watchlist"], responses={200: {"model": ApiEnvelope[list[WatchlistRow]]}})
def list_watchlist_api(
    account_id: int | None = Query(default=None),
    group_id: int | None = Query(default=None),
    stage: str | None = Query(default=None),
    source: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=1000),
    offset: int | None = Query(default=None, ge=0),
    user: CurrentUser = Depends(current_user),
):
    # K-1:stage/source 过滤、limit/offset 仅裁剪;响应仍 list(AO-3·不包 {items,total})
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=list_watchlist(
            user_id=user.id,
            account_id=account_id,
            group_id=group_id,
            stage=stage,
            source=source,
            limit=limit,
            offset=offset,
            active_only=True,
        )
    )


@router.post("/watchlist/batch", tags=["watchlist"], responses={200: {"model": ApiEnvelope[WatchlistBatchAddResult]}})
def batch_add_watchlist_api(
    payload: WatchlistBatchAddRequest,
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    """K-1 批量入池:幂等(已在池/已持仓 → skip 带 reason);INSERT 靠 server_default stage='CANDIDATE'。"""
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=batch_add_watchlist_items(
            user_id=user.id,
            account_id=account_id,
            family_id=user.id,
            items=[item.model_dump() for item in payload.items],
        )
    )


@router.patch("/watchlist/{item_id}", tags=["watchlist"], responses={200: {"model": ApiEnvelope[WatchlistRow]}})
def patch_watchlist_api(
    item_id: int,
    payload: WatchlistPatchRequest,
    user: CurrentUser = Depends(current_user),
):
    """K-1:归档(仅 stage='ARCHIVED'·复用 archive_watchlist_item 原子释放 uq)+ 改 note;其余 stage 拒 400(流转服务端专有·K-2)。"""
    try:
        data = patch_watchlist_item(item_id, user_id=user.id, stage=payload.stage, note=payload.note)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(data=data, message="watchlist updated")


@router.post("/watchlist", tags=["watchlist"], responses={200: {"model": ApiEnvelope[WatchlistRow]}})
def upsert_watchlist_api(
    payload: WatchlistUpsertRequest,
    user: CurrentUser = Depends(current_user),
):
    if payload.account_id is not None:
        try:
            assert_account_owned(user.id, payload.account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    values = payload.model_dump(exclude_unset=True)
    kwargs: dict[str, Any] = {}
    if "group_id" in values:
        kwargs["group_id"] = payload.group_id
    try:
        data = upsert_watchlist_item(
            ts_code=payload.ts_code,
            stock_name=payload.stock_name,
            family_id=user.id,
            user_id=user.id,
            account_id=payload.account_id,
            note=payload.note,
            source=payload.source,
            **kwargs,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(data=data, message="watchlist updated")


@router.delete("/watchlist/{ts_code}", tags=["watchlist"], responses={200: {"model": ApiEnvelope[WatchlistRow]}})
def remove_watchlist_api(
    ts_code: str,
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=remove_watchlist_item(ts_code, user_id=user.id, account_id=account_id),
        message="watchlist removed",
    )


@router.post("/stocks/{ts_code}/analyze", tags=["stocks"], responses={200: {"model": ApiEnvelope[StockAnalysisResult]}})
def analyze_stock_api(
    ts_code: str,
    payload: StockAnalysisWorkflowRequest | None = None,
    user: CurrentUser = Depends(current_user),
):
    options = payload or StockAnalysisWorkflowRequest(ts_code=ts_code)
    try:
        if options.account_id is not None:
            try:
                assert_account_owned(user.id, options.account_id)
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        config_service.assert_llm_profile_usable(user.id, options.llm_profile_id)
        result = run_stock_analysis_workflow(
            ts_code=ts_code,
            family_id=user.id,
            user_id=user.id,
            account_id=options.account_id,
            llm_profile_id=options.llm_profile_id,
            model=options.model,
            skip_llm=options.skip_llm,
        )
        return success_response(data=result, message="stock analysis generated")
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LLMClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stocks/{ts_code}/analyze/async", tags=["stocks"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def analyze_stock_async_api(
    ts_code: str,
    payload: StockAnalysisWorkflowRequest | None = None,
    user: CurrentUser = Depends(current_user),
):
    options = payload or StockAnalysisWorkflowRequest(ts_code=ts_code)
    return _enqueue_stock_analysis_task(payload=options, ts_code=ts_code, user=user)
