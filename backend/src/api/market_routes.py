from datetime import date
from enum import IntEnum

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from src.api.auth_dependencies import admin_user, current_user
from src.domain.schemas import (
    AdjFactorSyncRequest,
    DailyBasicSyncRequest,
    DailyQuotesSyncRequest,
    FinancialIndicatorSyncRequest,
    HoldingMarketDataSyncRequest,
    MarketBackfillRequest,
    MarketIncrementalRequest,
    MarketRepairRequest,
)
from src.api.response_models import (
    ApiEnvelope,
    DataSourceHealthResponse,
    DragonTigerDeskResponse,
    DragonTigerResponse,
    DragonTigerSeatsResponse,
    IndustryFundFlowResponse,
    IwencaiResponse,
    IwencaiStatus,
    LimitUpPoolResponse,
    ReconcileStaleResult,
    RepairNamesResult,
    StartJobResult,
    SyncJobRow,
)
from src.infrastructure.postgres import session_scope
from src.infrastructure.responses import success_response
from src.infrastructure.task_queue import enqueue_task_run
from src.infrastructure.tushare_client import TushareClientError
from src.services.account import account_workspace_service
from src.services.ops.auth_service import CurrentUser
from src.services.data_sync.data_source_health_service import (
    list_health as list_data_source_health,
    run_health_check as run_data_source_health,
)
from src.services.market.dragon_tiger_market_service import (
    fetch_dragon_tiger,
    fetch_dragon_tiger_by_ts_code,
    fetch_industry_fund_flow,
)
from src.services.market.limit_up_pool_service import limit_up_pool
from src.services.market.dragon_tiger_seats_service import dragon_tiger_seats, desk_appearances
from src.services.providers.iwencai_nl_service import query_iwencai, x_claw_configured
from src.services.market.market_backfill_service import (
    cancel_job as backfill_cancel_job,
    cleanup_orphan_data as market_cleanup_orphan_data,
    get_job as backfill_get_job,
    list_jobs as backfill_list_jobs,
    reconcile_stale_runs as market_reconcile_stale_runs,
    start_backfill as market_start_backfill,
    start_incremental as market_start_incremental,
    sync_trade_calendar,
)
from src.services.market.market_data_service import (
    latest_daily_quote_by_codes,
    latest_trade_date,
    sync_adj_factor,
    sync_daily_basic,
    sync_daily_quotes,
    sync_financial_indicator,
    sync_holding_market_data,
)
from src.services.data_sync.task_run_service import create_task_run, get_task_run, mark_task_failed, task_run_should_dispatch

router = APIRouter()


class DataSourceHealthHistoryDays(IntEnum):
    LATEST_ONLY = 0
    SEVEN_DAYS = 7
    THIRTY_DAYS = 30


def _parse_dataset_filter(datasets: str | None) -> list[str] | None:
    return [item.strip() for item in datasets.split(",") if item.strip()] if datasets else None

def _enqueue_market_task(
    *,
    task_type: str,
    payload: dict,
    idempotency_key: str | None,
    queued_message: str,
    existing_message: str,
    created_by_user_id: int | None = None,
    account_id: int | None = None,
):
    task = create_task_run(
        task_type=task_type,
        payload=payload,
        idempotency_key=idempotency_key,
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

@router.post("/market/daily-quotes/sync", tags=["market"])
def sync_daily_quotes_api(
    payload: DailyQuotesSyncRequest,
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=sync_daily_quotes(
                ts_code=payload.ts_code,
                start_date=payload.start_date,
                end_date=payload.end_date,
            ),
            message="daily quotes synced",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/market/daily-quotes/batch", tags=["market"])
def latest_daily_quotes_batch_api(
    ts_codes: str = Query(..., description="逗号分隔的 ts_code(≤50),如 600000.SH,000001.SZ"),
):
    codes = list(dict.fromkeys(code.strip().upper() for code in ts_codes.split(",") if code.strip()))
    if not codes:
        raise HTTPException(status_code=400, detail="ts_codes is empty")
    if len(codes) > 50:
        raise HTTPException(status_code=400, detail="ts_codes exceeds max 50")
    # 批量单查(latest_daily_quote_by_codes 内部消 per-code N+1);返 {ts_code: 最新日线行}。
    return success_response(data=latest_daily_quote_by_codes(codes))

@router.post("/market/daily-basic/sync", tags=["market"])
def sync_daily_basic_api(
    payload: DailyBasicSyncRequest,
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=sync_daily_basic(
                ts_code=payload.ts_code,
                start_date=payload.start_date,
                end_date=payload.end_date,
            ),
            message="daily basic synced",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/market/adj-factors/sync", tags=["market"])
def sync_adj_factor_api(
    payload: AdjFactorSyncRequest,
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=sync_adj_factor(
                ts_code=payload.ts_code,
                start_date=payload.start_date,
                end_date=payload.end_date,
            ),
            message="adjust factors synced",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/market/financial-indicators/sync", tags=["market"])
def sync_financial_indicator_api(
    payload: FinancialIndicatorSyncRequest,
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=sync_financial_indicator(
                ts_code=payload.ts_code,
                start_date=payload.start_date,
                end_date=payload.end_date,
            ),
            message="financial indicators synced",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/market/holdings/sync", tags=["market"])
def sync_holding_market_data_api(payload: HoldingMarketDataSyncRequest):
    raise HTTPException(status_code=410, detail="use /market/holdings/sync/account")

@router.post("/market/holdings/sync/account", tags=["market"])
def sync_account_holding_market_data_api(payload: HoldingMarketDataSyncRequest, user: CurrentUser = Depends(current_user)):
    if payload.portfolio_id is not None:
        raise HTTPException(status_code=410, detail="legacy portfolio_id holdings scope is retired; use account_id")
    try:
        ts_codes = account_workspace_service.list_position_ts_codes(user.id, payload.account_id)
        return success_response(
            data=sync_holding_market_data(
                portfolio_id=None,
                account_id=payload.account_id,
                ts_codes=ts_codes,
                start_date=payload.start_date,
                end_date=payload.end_date,
            ),
            message="holding market data synced",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/market/holdings/sync/async", tags=["market"])
def sync_holding_market_data_async_api(payload: HoldingMarketDataSyncRequest):
    raise HTTPException(status_code=410, detail="use /market/holdings/sync/account/async")

@router.post("/market/holdings/sync/account/async", tags=["market"])
def sync_account_holding_market_data_async_api(payload: HoldingMarketDataSyncRequest, user: CurrentUser = Depends(current_user)):
    if payload.portfolio_id is not None:
        raise HTTPException(status_code=410, detail="legacy portfolio_id holdings scope is retired; use account_id")
    try:
        ts_codes = account_workspace_service.list_position_ts_codes(user.id, payload.account_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    task_payload = {
        "portfolio_id": None,
        "account_id": payload.account_id,
        "user_id": user.id,
        "ts_codes": ts_codes,
        "start_date": payload.start_date.isoformat() if payload.start_date else None,
        "end_date": payload.end_date.isoformat() if payload.end_date else None,
    }
    return _enqueue_market_task(
        task_type="market.holding_sync",
        payload=task_payload,
        idempotency_key=payload.idempotency_key,
        queued_message="holding market data sync queued",
        existing_message="holding market data sync task exists",
        created_by_user_id=user.id,
        account_id=payload.account_id,
    )

@router.get("/market/holdings/ts-codes", tags=["market"])
def list_account_holding_ts_codes_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    if portfolio_id is not None:
        raise HTTPException(status_code=410, detail="legacy portfolio_id holdings scope is retired; use account_id")
    try:
        return success_response(data=account_workspace_service.list_position_ts_codes(user.id, account_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

@router.post("/market/backfill", tags=["market"], responses={200: {"model": ApiEnvelope[StartJobResult]}})
def market_backfill_api(
    payload: MarketBackfillRequest,
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=market_start_backfill(
                years=payload.years,
                end_date=payload.end_date,
                datasets=payload.datasets,
            ),
            message="backfill job started",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/market/backfill/async", tags=["market"])
def market_backfill_async_api(
    payload: MarketBackfillRequest,
    _: CurrentUser = Depends(admin_user),
):
    return _enqueue_market_task(
        task_type="market.backfill",
        payload={
            "years": payload.years,
            "datasets": payload.datasets,
            "end_date": payload.end_date.isoformat() if payload.end_date else None,
        },
        idempotency_key=payload.idempotency_key,
        queued_message="backfill queued",
        existing_message="backfill task exists",
    )

@router.post("/market/incremental-sync", tags=["market"], responses={200: {"model": ApiEnvelope[StartJobResult]}})
def market_incremental_sync_api(
    payload: MarketIncrementalRequest,
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=market_start_incremental(
                days_back=payload.days_back,
                datasets=payload.datasets,
                end_date=payload.end_date,
            ),
            message="incremental job started",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/market/incremental-sync/async", tags=["market"])
def market_incremental_sync_async_api(
    payload: MarketIncrementalRequest,
    _: CurrentUser = Depends(admin_user),
):
    return _enqueue_market_task(
        task_type="market.incremental_sync",
        payload={
            "days_back": payload.days_back,
            "datasets": payload.datasets,
            "end_date": payload.end_date.isoformat() if payload.end_date else None,
        },
        idempotency_key=payload.idempotency_key,
        queued_message="incremental sync queued",
        existing_message="incremental sync task exists",
    )

@router.get("/market/sync-jobs", tags=["market"], responses={200: {"model": ApiEnvelope[list[SyncJobRow]]}})
def market_sync_jobs_api(
    limit: int = Query(default=20, ge=1, le=200),
    _: CurrentUser = Depends(admin_user),  # 修复车 F-001·P0 admin gate(非 admin 403)
):
    return success_response(data=backfill_list_jobs(limit=limit))

@router.get("/market/sync-jobs/{job_id}", tags=["market"])
def market_sync_job_detail_api(
    job_id: int,
    _: CurrentUser = Depends(admin_user),
):
    record = backfill_get_job(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="job not found")
    return success_response(data=record)

@router.post("/market/sync-jobs/{job_id}/cancel", tags=["market"])
def market_sync_job_cancel_api(
    job_id: int,
    _: CurrentUser = Depends(admin_user),
):
    return success_response(data=backfill_cancel_job(job_id), message="cancel requested")

@router.post("/market/trade-calendar/sync", tags=["market"])
def market_trade_calendar_sync_api(
    start_date: date = Query(...),
    end_date: date = Query(...),
    exchange: str = Query(default="SSE"),
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=sync_trade_calendar(start_date, end_date, exchange),
            message="trade calendar synced",
        )
    except TushareClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/market/repair/async", tags=["market"])
def market_repair_async_api(
    payload: MarketRepairRequest,
    _: CurrentUser = Depends(admin_user),
):
    return _enqueue_market_task(
        task_type="market.repair",
        payload={
            "start_date": payload.start_date.isoformat() if payload.start_date else None,
            "end_date": payload.end_date.isoformat() if payload.end_date else None,
            "datasets": payload.datasets,
        },
        idempotency_key=payload.idempotency_key,
        queued_message="repair queued",
        existing_message="repair task exists",
    )

@router.get("/admin/data-sources/health", tags=["admin"], responses={200: {"model": ApiEnvelope[DataSourceHealthResponse]}})
def list_data_source_health_api(
    history_days: DataSourceHealthHistoryDays = Query(
        default=DataSourceHealthHistoryDays.LATEST_ONLY,
        description="可选 7/30 天健康历史汇总；0 保持 latest-only",
    ),
    _: CurrentUser = Depends(admin_user),  # 修复车 F-001·P0 admin gate(非 admin 403)
):
    return success_response(
        data=list_data_source_health(history_days=int(history_days))
    )

@router.post("/admin/data-sources/health/run", tags=["admin"], responses={200: {"model": ApiEnvelope[DataSourceHealthResponse]}})
def run_data_source_health_api(
    only_keys: str | None = Query(default=None, description="逗号分隔，留空则跑全部"),
    _: CurrentUser = Depends(admin_user),  # 修复车 F-001·P0 admin gate(非 admin 403)
):
    keys = [item.strip() for item in only_keys.split(",") if item.strip()] if only_keys else None
    return success_response(
        data=run_data_source_health(only_keys=keys),
        message="data source health checked",
    )

@router.get("/market/dragon-tiger", tags=["market"], responses={200: {"model": ApiEnvelope[DragonTigerResponse]}})
def dragon_tiger_api(
    days_back: int = Query(default=5, ge=1, le=3650),
    page_size: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ts_code: str | None = Query(default=None),
):
    if ts_code:
        try:
            data = fetch_dragon_tiger_by_ts_code(
                ts_code=ts_code,
                days_back=days_back,
                limit=page_size,
                offset=offset,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return success_response(data=data)
    return success_response(data=fetch_dragon_tiger(days_back=days_back, page_size=page_size))


@router.get("/market/dragon-tiger/seats", tags=["market"], responses={200: {"model": ApiEnvelope[DragonTigerSeatsResponse]}})
def dragon_tiger_seats_api(
    ts_code: str = Query(..., description="股票 ts_code，如 600000.SH"),
    trade_date: str | None = Query(default=None, description="YYYY-MM-DD；默认该股最近上榜日"),
):
    # ⑲ 席位:读表→miss on-demand 拉(带 Part B 节流);auth 跟同族(dragon-tiger 不挂 current_user、全局 deny 保护)。
    return success_response(data=dragon_tiger_seats(ts_code=ts_code, trade_date=trade_date))


@router.get("/market/dragon-tiger/desk", tags=["market"], responses={200: {"model": ApiEnvelope[DragonTigerDeskResponse]}})
def dragon_tiger_desk_api(
    seat_name: str = Query(..., description="营业部/席位名（游资追踪·跨股跨日）"),
    limit: int = Query(default=100, ge=1, le=500),
):
    return success_response(data=desk_appearances(seat_name=seat_name, limit=limit))


@router.get("/market/limit-up-pool", tags=["market"], responses={200: {"model": ApiEnvelope[LimitUpPoolResponse]}})
def limit_up_pool_api(
    date: str | None = Query(default=None, description="YYYYMMDD;默认今日"),
    tier: str = Query(default="zt", description="zt=涨停池 / zb=炸板池 / yesterday=昨日涨停"),
):
    # auth 跟同族(dragon-tiger):不挂 current_user、全局 deny-by-default 已要求登录。
    # 盘中数据短 TTL 缓存(service 内 45s);诚实口径见响应 fetched_at/as_of_note/sources。
    return success_response(data=limit_up_pool(date_str=date, tier=tier))

@router.get("/market/industry-fund-flow", tags=["market"], responses={200: {"model": ApiEnvelope[IndustryFundFlowResponse]}})
def industry_fund_flow_api(page_size: int = Query(default=30, ge=5, le=100)):
    return success_response(data=fetch_industry_fund_flow(page_size=page_size))

@router.get("/iwencai/status", tags=["iwencai"], responses={200: {"model": ApiEnvelope[IwencaiStatus]}})
def iwencai_status_api():
    return success_response(data={"x_claw_configured": x_claw_configured()})

@router.get("/iwencai/query", tags=["iwencai"], responses={200: {"model": ApiEnvelope[IwencaiResponse]}})
def iwencai_query_api(
    q: str = Query(..., description="自然语言查询，如 '今日涨停股'"),
    perpage: int = Query(default=30, ge=1, le=100),
    page: int = Query(default=1, ge=1, le=20),
):
    return success_response(data=query_iwencai(q, page=page, perpage=perpage))

@router.post("/admin/positions/repair-names", tags=["admin"], responses={200: {"model": ApiEnvelope[RepairNamesResult]}})
def repair_position_names_api(_: CurrentUser = Depends(admin_user)):
    with session_scope() as session:
        rows = session.execute(
            # tenant-ok: admin-gated maintenance scans positions only to repair stock names.
            text(
                """
                SELECT p.id, p.ts_code, m.name AS correct_name
                FROM account_positions p
                JOIN stock_metadata m ON p.ts_code = m.ts_code
                WHERE p.status = 'ACTIVE'
                  AND (
                    p.stock_name IS NULL OR p.stock_name = ''
                    OR p.stock_name LIKE '%?%' OR p.stock_name LIKE '%锟%'
                  )
                """
            )
        ).mappings().all()
        fixed = []
        for row in rows:
            correct = row.get("correct_name")
            if correct:
                session.execute(
                    # tenant-ok: admin-gated maintenance updates the position row selected above by id.
                    text(
                        """
                        UPDATE account_positions
                        SET stock_name = :stock_name, updated_at = now()
                        WHERE id = :position_id
                        """
                    ),
                    {"stock_name": correct, "position_id": int(row["id"])},
                )
                fixed.append({"id": int(row["id"]), "ts_code": row["ts_code"], "name": correct})
    return success_response(
        data={"fixed_count": len(fixed), "fixed": fixed},
        message=f"repaired {len(fixed)} position names",
    )

@router.post("/market/reconcile-stale", tags=["market"], responses={200: {"model": ApiEnvelope[ReconcileStaleResult]}})
def market_reconcile_stale_api(_: CurrentUser = Depends(admin_user)):
    return success_response(data=market_reconcile_stale_runs(), message="reconciled")

@router.post("/market/cleanup-orphan", tags=["market"])
def market_cleanup_orphan_api(_: CurrentUser = Depends(admin_user)):
    return success_response(data=market_cleanup_orphan_data(), message="cleanup ok")

@router.get("/market/cache-status", tags=["market"])
def market_cache_status_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    if portfolio_id is not None:
        raise HTTPException(status_code=410, detail="legacy portfolio_id holdings scope is retired; use account_id")
    try:
        ts_codes = account_workspace_service.list_position_ts_codes(user.id, account_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    items = [
        {
            "ts_code": ts_code,
            "daily_quotes_latest": latest_trade_date(ts_code, "daily_quotes"),
            "daily_basic_latest": latest_trade_date(ts_code, "daily_basic"),
        }
        for ts_code in ts_codes
    ]
    return success_response(data={"portfolio_id": None, "account_id": account_id, "items": items})
