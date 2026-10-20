from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth_dependencies import admin_user, current_user
from src.domain.schemas import (
    BackupRequest,
    FundamentalIncrementalSyncRequest,
    InstrumentUpsert,
    RecommendationCreate,
    TableExportRequest,
)
from src.api.response_models import (
    ApiEnvelope,
    BackupFile,
    BalanceRow,
    CashflowRow,
    IncomeRow,
    InstrumentRow,
    RecommendationEvaluateResult,
    RecommendationRow,
    RecommendationStats,
    TableExportResult,
)
from src.infrastructure.responses import success_response
from src.infrastructure.task_queue import enqueue_task_run
from src.services.account.account_report_service import get_user_report
from src.services.account.account_workspace_service import assert_account_owned
from src.services.ops.auth_service import CurrentUser
from src.services.ops.backup_service import backup_database, export_table_csv, list_backups
from src.services.fundamental.fundamental_service import (
    cache_status as fundamental_cache_status,
    list_balance_sheet,
    list_cashflow as list_cashflow_statements,
    list_income,
)
from src.services.fundamental.fundamental_incremental_service import list_fundamental_incremental_targets
from src.services.ops.instrument_service import (
    SUPPORTED_TYPES as INSTRUMENT_TYPES,
    get_instrument,
    list_instruments,
    upsert_instrument,
)
from src.services.ops.recommendation_service import (
    evaluate_recommendations,
    list_recommendations,
    recommendation_stats,
    record_recommendation,
)
from src.services.data_sync.task_run_service import create_task_run, get_task_run, mark_task_failed

router = APIRouter()

def _enqueue_management_task(
    *,
    task_type: str,
    payload: dict,
    idempotency_key: str | None,
    queued_message: str,
    existing_message: str,
    created_by_user_id: int | None = None,
    account_id: int | None = None,
    max_retries: int = 0,
    timeout_seconds: int | None = None,
):
    task = create_task_run(
        task_type=task_type,
        payload=payload,
        idempotency_key=idempotency_key,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
        max_retries=max_retries,
        retry_delay_seconds=60,
        timeout_seconds=timeout_seconds,
    )
    dispatch = None
    if task.get("status") == "queued":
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

@router.get("/instruments/types", tags=["instruments"], responses={200: {"model": ApiEnvelope[list[str]]}})
def list_instrument_types_api():
    return success_response(data=sorted(INSTRUMENT_TYPES))

@router.get("/instruments", tags=["instruments"], responses={200: {"model": ApiEnvelope[list[InstrumentRow]]}})
def list_instruments_api(
    instrument_type: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
):
    try:
        return success_response(data=list_instruments(instrument_type=instrument_type, limit=limit))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/instruments", tags=["instruments"], responses={200: {"model": ApiEnvelope[InstrumentRow]}})
def upsert_instrument_api(
    payload: InstrumentUpsert,
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            data=upsert_instrument(
                ts_code=payload.ts_code,
                instrument_type=payload.instrument_type,
                name=payload.name,
                exchange=payload.exchange,
                currency=payload.currency,
                list_date=payload.list_date,
                delist_date=payload.delist_date,
                extra=payload.extra,
            ),
            message="instrument upserted",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/instruments/{ts_code}", tags=["instruments"])
def get_instrument_api(ts_code: str):
    record = get_instrument(ts_code)
    if record is None:
        raise HTTPException(status_code=404, detail="instrument not found")
    return success_response(data=record)

@router.post("/cash-flows", tags=["cash-flows"])
def create_cash_flow_api():
    raise HTTPException(status_code=410, detail="legacy cash-flow API is retired; use /investment-accounts/{account_id}/cash-flows")

@router.get("/cash-flows", tags=["cash-flows"])
def list_cash_flows_api(
    family_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    flow_type: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=2000),
):
    raise HTTPException(status_code=410, detail="legacy cash-flow API is retired; use /investment-accounts/cash-flows")

@router.get("/cash-flows/summary", tags=["cash-flows"])
def cash_flow_summary_api(
    family_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
):
    raise HTTPException(status_code=410, detail="legacy cash-flow API is retired; use /investment-accounts/cash-flows")

@router.get("/backup/list", tags=["backup"], responses={200: {"model": ApiEnvelope[list[BackupFile]]}})
def backup_list_api(
    _: CurrentUser = Depends(admin_user),  # 修复车 F-001·P0 admin gate(非 admin 403)
):
    return success_response(data=list_backups())

@router.post("/backup/database", tags=["backup"], responses={200: {"model": ApiEnvelope[BackupFile]}})
def backup_database_api(
    payload: BackupRequest | None = None,
    _: CurrentUser = Depends(admin_user),  # 修复车 F-001·P0 admin gate(非 admin 403)
):
    options = payload or BackupRequest()
    try:
        return success_response(data=backup_database(label=options.label), message="backup created")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

@router.post("/backup/export-table", tags=["backup"], responses={200: {"model": ApiEnvelope[TableExportResult]}})
def backup_export_table_api(
    payload: TableExportRequest,
    # F-002(导出无界)拆二期:table allowlist + size cap + streaming/async;本车先以 admin gate 堵 USER 越权导出
    _: CurrentUser = Depends(admin_user),  # 修复车 F-001·P0 admin gate(非 admin 403)
):
    try:
        return success_response(data=export_table_csv(payload.table), message="table exported")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/fundamentals/{ts_code}/income", tags=["fundamentals"], responses={200: {"model": ApiEnvelope[list[IncomeRow]]}})
def list_income_api(ts_code: str, limit: int = Query(default=12, ge=1, le=100)):
    return success_response(data=list_income(ts_code=ts_code, limit=limit))

@router.get("/fundamentals/{ts_code}/balance", tags=["fundamentals"], responses={200: {"model": ApiEnvelope[list[BalanceRow]]}})
def list_balance_api(ts_code: str, limit: int = Query(default=12, ge=1, le=100)):
    return success_response(data=list_balance_sheet(ts_code=ts_code, limit=limit))

@router.get("/fundamentals/{ts_code}/cashflow", tags=["fundamentals"], responses={200: {"model": ApiEnvelope[list[CashflowRow]]}})
def list_cashflow_statements_api(ts_code: str, limit: int = Query(default=12, ge=1, le=100)):
    return success_response(data=list_cashflow_statements(ts_code=ts_code, limit=limit))

@router.get("/fundamentals/{ts_code}/cache-status", tags=["fundamentals"])
def fundamentals_cache_status_api(ts_code: str):
    return success_response(data=fundamental_cache_status(ts_code=ts_code))

@router.post("/fundamentals/incremental-sync/targets", tags=["fundamentals"])
def fundamental_incremental_targets_api(
    payload: FundamentalIncrementalSyncRequest,
    user: CurrentUser = Depends(admin_user),
):
    user_id = payload.user_id if payload.user_id is not None else None
    return success_response(
        data=list_fundamental_incremental_targets(
            ts_codes=payload.ts_codes,
            user_id=user_id,
            account_id=payload.account_id,
            max_symbols=payload.max_symbols,
            stale_days=payload.stale_days,
            force=payload.force,
        ),
        message=f"fundamental targets prepared by admin {user.id}",
    )

@router.post("/fundamentals/incremental-sync/async", tags=["fundamentals"])
def fundamental_incremental_sync_async_api(
    payload: FundamentalIncrementalSyncRequest,
    user: CurrentUser = Depends(admin_user),
):
    task_payload = payload.model_dump()
    task_payload["user_id"] = payload.user_id
    return _enqueue_management_task(
        task_type="fundamental.incremental_sync",
        payload=task_payload,
        idempotency_key=payload.idempotency_key,
        queued_message="fundamental incremental sync queued",
        existing_message="fundamental incremental sync already queued",
        created_by_user_id=user.id,
        account_id=payload.account_id,
        max_retries=1,
        timeout_seconds=7200,
    )

@router.post("/recommendations", tags=["recommendations"])
def create_recommendation_api(
    payload: RecommendationCreate,
    user: CurrentUser = Depends(current_user),
):
    try:
        account_id = payload.account_id
        if payload.report_id is not None:
            report = get_user_report(user.id, payload.report_id)
            if report is None:
                raise HTTPException(status_code=404, detail="report not found")
            if account_id is None:
                account_id = report.get("account_id")
        if account_id is not None:
            assert_account_owned(user.id, int(account_id))
        return success_response(
            data=record_recommendation(
                ts_code=payload.ts_code,
                action=payload.action,
                rationale=payload.rationale,
                family_id=user.id,
                user_id=user.id,
                account_id=account_id,
                portfolio_id=None,
                report_id=payload.report_id,
                horizon_days=payload.horizon_days,
                reference_price=payload.reference_price,
                target_price=payload.target_price,
                stop_loss_price=payload.stop_loss_price,
                notes=payload.notes,
            ),
            message="recommendation recorded",
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/recommendations", tags=["recommendations"], response_model=ApiEnvelope[list[RecommendationRow]])
def list_recommendations_api(
    account_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    ts_code: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    user: CurrentUser = Depends(current_user),
):
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=list_recommendations(
            user_id=user.id,
            account_id=account_id,
            status=status,
            ts_code=ts_code,
            limit=limit,
        )
    )

@router.post("/recommendations/evaluate", tags=["recommendations"], response_model=ApiEnvelope[RecommendationEvaluateResult])
def evaluate_recommendations_api(
    only_due: bool = Query(default=True),
    _user: CurrentUser = Depends(admin_user),
):
    return success_response(
        data=evaluate_recommendations(only_due=only_due),
        message="recommendations evaluated",
    )

@router.get("/recommendations/stats", tags=["recommendations"], response_model=ApiEnvelope[RecommendationStats])
def recommendations_stats_api(
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=recommendation_stats(
            user_id=user.id,
            account_id=account_id,
        )
    )
