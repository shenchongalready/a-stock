import logging
from datetime import date
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from src.api.auth_dependencies import admin_user, current_user
from src.api.response_models import (
    ApiEnvelope,
    DataSyncCatchupPlan,
    DataSyncCatchupResponse,
    DataSyncCoverageSnapshot,
    DataSyncStrategyResponse,
    HealthStatus,
    MetaPayload,
    NewsGovernanceAudit,
    NewsIngestReplayResult,
    NewsObjectRefsResponse,
    ObjectAccessAuditsResponse,
    ObjectAssetsResponse,
    OpsDashboard,
    TaskRunEnqueueResponse,
)
from src.config.settings import settings
from src.infrastructure.postgres import postgres_health
from src.infrastructure.responses import success_response
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.infrastructure.task_queue import enqueue_task_run
from src.services.data_sync.task_concurrency_service import (
    canonical_task_fingerprint,
    existing_task_matches_fingerprint,
)
from src.services.data_sync.task_error_service import capture_task_exception
from src.services.data_sync.task_run_service import (
    create_task_run,
    get_task_run,
    get_task_run_by_idempotency_key,
    mark_task_failed,
    project_public_task_run,
    task_run_should_dispatch,
)
from src.services.account.attribution_input_version_service import (
    AttributionInputsUnavailable,
    METHODOLOGY_VERSION,
)
from src.services.account.attribution_snapshot_service import (
    TASK_MAX_RETRIES as ATTRIBUTION_SNAPSHOT_MAX_RETRIES,
    TASK_TIMEOUT_SECONDS as ATTRIBUTION_SNAPSHOT_TIMEOUT_SECONDS,
    TASK_TYPE as ATTRIBUTION_SNAPSHOT_TASK_TYPE,
    prepare_attribution_snapshot_refresh,
)
from src.services.ops.analytics_store_status_service import analytics_store_runtime_status
from src.services.data_sync.timescale_migration_audit_service import (
    build_timescale_replay_plan,
    export_timescale_parquet,
    run_timescale_diff_report,
    run_timescale_replay,
)
from src.services.data_sync.timescale_reconciliation_service import run_timescale_reconciliation
from src.services.market.market_signal_coverage_service import build_market_signal_quality_report
from src.services.news.news_governance_audit_service import build_news_governance_audit
from src.services.ops.ops_monitoring_service import build_ops_dashboard
from src.services.data_sync.data_sync_strategy_service import (
    build_data_backfill_plan,
    list_dataset_policies,
)
from src.services.data_sync.data_coverage_snapshot_service import (
    peek_data_coverage_snapshot,
)
from src.services.event.event_study_snapshot_service import get_event_study_stat_snapshot
from src.services.ops.provider_health_snapshot_service import get_provider_health_snapshot
from src.services.data_sync.data_catchup_plan_service import build_data_catchup_plan
from src.services.ops.auth_service import CurrentUser
from src.services.news.news_dedup_service import replay_news_ingest_batch
from src.services.providers.object_storage_service import (
    ManagedObjectStream,
    list_news_object_refs,
    list_object_access_audits,
    list_object_assets,
    object_storage_runtime_status,
    read_object_asset_content,
)
from src.services.ops import config_service

router = APIRouter()
logger = logging.getLogger(__name__)


class _ManagedObjectStreamingResponse(StreamingResponse):
    """Finalize object streams for every ASGI completion or interruption path."""

    def __init__(self, managed_stream: ManagedObjectStream, **kwargs) -> None:
        self._managed_stream = managed_stream.manage_by_response()
        super().__init__(self._managed_stream, **kwargs)

    async def __call__(self, scope, receive, send) -> None:
        disconnected = False

        async def tracked_receive():
            nonlocal disconnected
            message = await receive()
            if message["type"] == "http.disconnect":
                disconnected = True
            return message

        completed = False
        try:
            await super().__call__(scope, tracked_receive, send)
            completed = not disconnected
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(self._managed_stream.finalize, completed=completed)


class TimescaleReplayRequest(BaseModel):
    tables: list[str] | None = None
    batch_size: int = Field(default=50_000, ge=1, le=200_000)
    limit: int | None = Field(default=None, ge=1)
    dry_run: bool = True

class TimescaleParquetExportRequest(BaseModel):
    table: str
    start: date | None = None
    end: date | None = None
    ts_codes: list[str] | None = None
    limit: int | None = Field(default=100_000, ge=1)
    chunk_size: int = Field(default=50_000, ge=1, le=200_000)
    output_root: str | None = None

class MarketSignalBackfillRequest(BaseModel):
    days: int = Field(default=365, ge=1, le=3000)
    max_symbols: int = Field(default=20, ge=1, le=10000)
    ts_codes: list[str] | None = None
    include_fund_flow: bool = True
    include_dragon_tiger: bool = True
    include_hot_snapshot: bool = True
    align_to_quote_history_start: bool = False
    fund_flow_workers: int | None = Field(default=None, ge=1, le=16)
    dry_run: bool = True
    idempotency_key: str | None = None

class NewsIngestReplayRequest(BaseModel):
    dry_run: bool = True
    limit_per_source: int | None = Field(default=None, ge=1, le=100)
    account_id: int | None = None
    ts_codes: list[str] | None = None
    days: int | None = Field(default=None, ge=1, le=365)

class DataCatchupRequest(BaseModel):
    max_market_days_back: int = Field(default=60, ge=1, le=60)
    max_symbols: int = Field(default=300, ge=1, le=10000)
    include_news: bool = True
    include_fundamentals: bool = True
    include_followups: bool = True
    action_ids: list[str] | None = None
    idempotency_key: str | None = None

class DataCoverageSnapshotRefreshRequest(BaseModel):
    force_refresh: bool = True
    idempotency_key: str | None = None

class EventStudySnapshotRefreshRequest(BaseModel):
    window_days: int = Field(default=365, ge=1, le=4000)
    force_refresh: bool = True
    idempotency_key: str | None = None

class ProviderHealthSnapshotRefreshRequest(BaseModel):
    window_minutes: int = Field(default=1440, ge=5, le=10080)
    force_refresh: bool = True
    idempotency_key: str | None = None


class AttributionSnapshotRefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int = Field(gt=0)
    account_id: int = Field(gt=0)
    start_date: date
    end_date: date
    benchmark_index_code: str = Field(default="000300.SH", min_length=1, max_length=24)
    methodology_version: str = Field(
        default=METHODOLOGY_VERSION,
        min_length=1,
        max_length=64,
    )
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=160)


@router.get("/health", tags=["health"], responses={200: {"model": ApiEnvelope[HealthStatus]}})
def health_check():
    return success_response(data={"status": "ok"})

@router.get("/health/db", tags=["health"])
def database_health_check():
    health = postgres_health()
    return success_response(
        data={
            **health,
            "primary_database": "postgresql_timescale",
            "duckdb_status": "retired",
            "duckdb_note": "DuckDB is no longer initialized or used by production API startup.",
        }
    )

@router.get("/health/postgres", tags=["health"])
def postgres_health_check():
    return success_response(data=postgres_health())

@router.get("/admin/ops/dashboard", tags=["admin"], responses={200: {"model": ApiEnvelope[OpsDashboard]}})
def ops_dashboard(hours: int = 24, _: object = Depends(admin_user)):
    bounded_hours = max(1, min(int(hours), 168))
    return success_response(
        data=build_ops_dashboard(hours=bounded_hours),
        message="ops dashboard generated",
    )

@router.get("/admin/data-sync/strategy", tags=["admin"], responses={200: {"model": ApiEnvelope[DataSyncStrategyResponse]}})
def data_sync_strategy(_: object = Depends(admin_user)):
    # OPS-PERF ①(2026-07-16):audit 改读现成 coverage snapshot(23.8ms·只读不算)——原
    # build_data_sync_strategy_audit 每请求 17 数据集精确 COUNT/MIN/MAX/COUNT DISTINCT
    # 全表扫=27.63s 实测。精确审计走异步手动刷新:POST /admin/data-sync/coverage-snapshot/async
    # (既有端点·enqueue data.coverage_snapshot·FE-050 配按钮);无 snapshot 时 audit=null +
    # audit_available=false 诚实提示(绝不同步扫 27s)。
    snapshot = peek_data_coverage_snapshot()
    return success_response(
        data={
            "policies": list_dataset_policies(),
            "audit": snapshot,
            "audit_available": snapshot is not None,
            "audit_source": "coverage_snapshot",
            "audit_generated_at": (snapshot or {}).get("generated_at"),
            "refresh_hint": "POST /admin/data-sync/coverage-snapshot/async",
        },
        message="data sync strategy loaded" if snapshot is not None else "audit snapshot missing; trigger async refresh",
    )

@router.get("/admin/data-sync/coverage-snapshot", tags=["admin"], responses={200: {"model": ApiEnvelope[DataSyncCoverageSnapshot]}})
def data_sync_coverage_snapshot(
    force_refresh: bool = False,
    _: object = Depends(admin_user),
):
    # OPS-PERF 孪生修(2026-07-17):原 get_data_coverage_snapshot 冷径(get_or_set_json miss)
    # 同步跑 27.6-45s 精确审计——正是 strategy 端点当初引入 peek 的同一坑,本端点漏改。
    # ①peek-only:有快照返快照(shape 零变);空态返 {snapshot:null, refresh_hint}(绝不同步算);
    # ②force_refresh=请求刷新非等待刷新 → 转发既有异步任务返 task id。
    if force_refresh:
        return data_sync_coverage_snapshot_async(DataCoverageSnapshotRefreshRequest(force_refresh=True), _=_)
    snapshot = peek_data_coverage_snapshot()
    if snapshot is None:
        return success_response(
            data={"snapshot": None, "refresh_hint": "POST /admin/data-sync/coverage-snapshot/async"},
            message="coverage snapshot not materialized; trigger async refresh",
        )
    return success_response(data=snapshot, message="data coverage snapshot loaded")

@router.post("/admin/data-sync/coverage-snapshot/async", tags=["admin"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def data_sync_coverage_snapshot_async(payload: DataCoverageSnapshotRefreshRequest, _: object = Depends(admin_user)):
    task_payload = {"force_refresh": payload.force_refresh}
    # BE-017(2026-07-16):删固定永久 idempotency_key 兜底(原 `or "data-coverage-…:v1"` 定值串)
    # ——首次 succeeded 后所有后续 POST 永远复用旧终态任务=刷新永久失效(前端真核定罪)。
    # 防抖改走 policy 的 concurrency_key(仅 queued/running 单飞·终态后放行;运行中重复点=
    # 复用活任务返 existing id=正确防抖)。用户显式传 idempotency_key 仍尊重(调用方自担语义)。
    task = create_task_run(
        task_type="data.coverage_snapshot",
        payload=task_payload,
        idempotency_key=payload.idempotency_key,
        max_retries=1,
        timeout_seconds=900,
    )
    dispatch = None
    if task.get("status") == "queued":
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message="data coverage snapshot queued" if dispatch else "data coverage snapshot task exists",
    )

@router.get("/admin/events/study-snapshot", tags=["admin"])
def event_study_snapshot(
    window_days: int = 365,
    force_refresh: bool = False,
    _: object = Depends(admin_user),
):
    return success_response(
        data=get_event_study_stat_snapshot(
            window_days=max(1, min(int(window_days), 4000)),
            force_refresh=force_refresh,
        ),
        message="event study snapshot generated" if force_refresh else "event study snapshot loaded",
    )

@router.post("/admin/events/study-snapshot/async", tags=["admin"])
def event_study_snapshot_async(payload: EventStudySnapshotRefreshRequest, _: object = Depends(admin_user)):
    task_payload = {"window_days": payload.window_days, "force_refresh": payload.force_refresh}
    task = create_task_run(
        task_type="event.study_snapshot",
        payload=task_payload,
        idempotency_key=payload.idempotency_key or f"event-study-snapshot:global:v1:{payload.window_days}",
        max_retries=1,
        timeout_seconds=900,
    )
    dispatch = None
    if task.get("status") == "queued":
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message="event study snapshot queued" if dispatch else "event study snapshot task exists",
    )

@router.get("/admin/providers/health-snapshot", tags=["admin"])
def provider_health_snapshot(
    window_minutes: int = 1440,
    force_refresh: bool = False,
    _: object = Depends(admin_user),
):
    return success_response(
        data=get_provider_health_snapshot(
            window_minutes=max(5, min(int(window_minutes), 10080)),
            force_refresh=force_refresh,
        ),
        message="provider health snapshot generated" if force_refresh else "provider health snapshot loaded",
    )

@router.post("/admin/providers/health-snapshot/async", tags=["admin"])
def provider_health_snapshot_async(payload: ProviderHealthSnapshotRefreshRequest, _: object = Depends(admin_user)):
    task_payload = {"window_minutes": payload.window_minutes, "force_refresh": payload.force_refresh}
    task = create_task_run(
        task_type="provider.health_snapshot",
        payload=task_payload,
        idempotency_key=payload.idempotency_key or f"provider-health-snapshot:global:v1:{payload.window_minutes}",
        max_retries=1,
        timeout_seconds=300,
    )
    dispatch = None
    if task.get("status") == "queued":
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message="provider health snapshot queued" if dispatch else "provider health snapshot task exists",
    )


@router.post(
    "/admin/analytics/portfolio/attribution/snapshot-refresh",
    tags=["admin"],
    responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}},
)
def attribution_snapshot_refresh(
    payload: AttributionSnapshotRefreshRequest,
    admin: CurrentUser = Depends(admin_user),
):
    try:
        prepared = prepare_attribution_snapshot_refresh(
            user_id=payload.user_id,
            account_id=payload.account_id,
            start_date=payload.start_date,
            end_date=payload.end_date,
            benchmark_index_code=payload.benchmark_index_code,
            methodology_version=payload.methodology_version,
        )
    except AttributionInputsUnavailable as exc:
        raise HTTPException(
            status_code=409,
            detail="attribution snapshot inputs are not ready",
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    idempotency_key = (
        f"attribution-snapshot-client:{payload.idempotency_key}"
        if payload.idempotency_key
        else prepared["canonical_idempotency_key"]
    )
    try:
        if payload.idempotency_key:
            _assert_attribution_client_key_canonical(
                idempotency_key=idempotency_key,
                task_payload=prepared["task_payload"],
                created_by_user_id=admin.id,
                account_id=payload.account_id,
            )
        task = create_task_run(
            task_type=ATTRIBUTION_SNAPSHOT_TASK_TYPE,
            payload=prepared["task_payload"],
            idempotency_key=idempotency_key,
            created_by_user_id=admin.id,
            account_id=payload.account_id,
            max_retries=ATTRIBUTION_SNAPSHOT_MAX_RETRIES,
            timeout_seconds=ATTRIBUTION_SNAPSHOT_TIMEOUT_SECONDS,
        )
        if payload.idempotency_key:
            _assert_attribution_task_canonical(
                task=task,
                task_payload=prepared["task_payload"],
                created_by_user_id=admin.id,
                account_id=payload.account_id,
            )
    except TaskConcurrencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    dispatch = None
    if task_run_should_dispatch(task):
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            public_error = capture_task_exception(
                logger,
                exc,
                task_id=int(task["id"]),
                task_type=ATTRIBUTION_SNAPSHOT_TASK_TYPE,
                phase="dispatch",
                error_code="ATTRIBUTION_SNAPSHOT_DISPATCH_FAILED",
            )
            mark_task_failed(
                int(task["id"]),
                error_code="DISPATCH_FAILED",
                error_summary=public_error,
            )
            raise HTTPException(status_code=503, detail=public_error) from exc
    public_task = project_public_task_run(get_task_run(int(task["id"])) or task)
    return success_response(
        data={"task": public_task, "dispatch": dispatch},
        message=(
            "attribution snapshot queued"
            if dispatch
            else "attribution snapshot task exists"
        ),
    )


def _assert_attribution_client_key_canonical(
    *,
    idempotency_key: str,
    task_payload: dict,
    created_by_user_id: int,
    account_id: int,
) -> None:
    """Reject a client-key collision before any terminal TaskRun can be reused."""

    existing = get_task_run_by_idempotency_key(idempotency_key)
    if existing is None:
        return
    _assert_attribution_task_canonical(
        task=existing,
        task_payload=task_payload,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
    )


def _assert_attribution_task_canonical(
    *,
    task: dict,
    task_payload: dict,
    created_by_user_id: int,
    account_id: int,
) -> None:
    fingerprint = canonical_task_fingerprint(
        task_type=ATTRIBUTION_SNAPSHOT_TASK_TYPE,
        payload=task_payload,
        created_by_user_id=int(created_by_user_id),
        account_id=int(account_id),
    )
    if not existing_task_matches_fingerprint(task, fingerprint):
        raise TaskConcurrencyConflict(
            task_type=ATTRIBUTION_SNAPSHOT_TASK_TYPE,
            existing_task_id=int(task["id"]),
        )


@router.get("/admin/data-sync/backfill-plan", tags=["admin"])
def data_sync_backfill_plan(
    include_monitor: bool = False,
    max_symbols: int = 10000,
    _: object = Depends(admin_user),
):
    bounded_max_symbols = max(1, min(int(max_symbols), 10000))
    return success_response(
        data=build_data_backfill_plan(
            include_monitor=include_monitor,
            max_symbols=bounded_max_symbols,
        ),
        message="data sync backfill plan generated",
    )

@router.get("/admin/data-sync/catch-up-plan", tags=["admin"], responses={200: {"model": ApiEnvelope[DataSyncCatchupPlan]}})
def data_sync_catchup_plan(
    max_market_days_back: int = 60,
    max_symbols: int = 300,
    include_news: bool = True,
    include_fundamentals: bool = True,
    include_followups: bool = True,
    _: object = Depends(admin_user),
):
    return success_response(
        data=build_data_catchup_plan(
            max_market_days_back=max(1, min(int(max_market_days_back), 60)),
            max_symbols=max(1, min(int(max_symbols), 10000)),
            include_news=include_news,
            include_fundamentals=include_fundamentals,
            include_followups=include_followups,
        ),
        message="data catch-up plan generated",
    )

@router.post("/admin/data-sync/catch-up/async", tags=["admin"], responses={200: {"model": ApiEnvelope[DataSyncCatchupResponse]}})
def data_sync_catchup_async(payload: DataCatchupRequest, _: object = Depends(admin_user)):
    plan = build_data_catchup_plan(
        max_market_days_back=payload.max_market_days_back,
        max_symbols=payload.max_symbols,
        include_news=payload.include_news,
        include_fundamentals=payload.include_fundamentals,
        include_followups=payload.include_followups,
    )
    task = create_task_run(
        task_type="data.catchup_once",
        payload=payload.model_dump(exclude={"idempotency_key"}),
        idempotency_key=payload.idempotency_key or str(plan.get("idempotency_key")),
        max_retries=1,
        timeout_seconds=14400,
    )
    dispatch = None
    if task.get("status") == "queued":
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch, "plan": plan},
        message="data catch-up queued" if dispatch else "data catch-up task exists",
    )

@router.get("/admin/timescale/reconciliation", tags=["admin"])
def timescale_reconciliation_check(
    persist: bool = False,
    target_tables: str | None = None,
    mode: str = "exact",
    _: object = Depends(admin_user),
):
    tables = [item.strip() for item in target_tables.split(",") if item.strip()] if target_tables else None
    return success_response(
        data=run_timescale_reconciliation(persist=persist, target_tables=tables, mode=mode),
        message="timescale reconciliation checked",
    )

@router.get("/admin/timescale/diff", tags=["admin"])
def timescale_diff_report(
    sample_size: int = 25,
    target_tables: str | None = None,
    mode: str = "exact",
    _: object = Depends(admin_user),
):
    tables = [item.strip() for item in target_tables.split(",") if item.strip()] if target_tables else None
    return success_response(
        data=run_timescale_diff_report(sample_size=sample_size, target_tables=tables, mode=mode),
        message="timescale diff report generated",
    )

@router.get("/admin/timescale/replay-plan", tags=["admin"])
def timescale_replay_plan(
    include_ok: bool = False,
    target_tables: str | None = None,
    mode: str = "exact",
    _: object = Depends(admin_user),
):
    tables = [item.strip() for item in target_tables.split(",") if item.strip()] if target_tables else None
    return success_response(
        data=build_timescale_replay_plan(include_ok=include_ok, target_tables=tables, mode=mode),
        message="timescale replay plan generated",
    )

@router.post("/admin/timescale/replay", tags=["admin"])
def timescale_replay(payload: TimescaleReplayRequest, _: object = Depends(admin_user)):
    return success_response(
        data=run_timescale_replay(
            tables=payload.tables,
            batch_size=payload.batch_size,
            limit=payload.limit,
            dry_run=payload.dry_run,
        ),
        message="timescale replay completed" if not payload.dry_run else "timescale replay dry run completed",
    )

@router.post("/admin/timescale/parquet-export", tags=["admin"])
def timescale_parquet_export(payload: TimescaleParquetExportRequest, _: object = Depends(admin_user)):
    return success_response(
        data=export_timescale_parquet(
            table=payload.table,
            start=payload.start,
            end=payload.end,
            ts_codes=payload.ts_codes,
            limit=payload.limit,
            chunk_size=payload.chunk_size,
            output_root=payload.output_root,
        ),
        message="timescale parquet export completed",
    )

@router.get("/admin/timescale/market-signals/quality", tags=["admin"])
def market_signal_quality(
    start: date | None = None,
    end: date | None = None,
    ts_codes: str | None = None,
    max_missing: int = 50,
    active_lag_days: int = 10,
    _: object = Depends(admin_user),
):
    codes = [item.strip() for item in ts_codes.split(",") if item.strip()] if ts_codes else None
    return success_response(
        data=build_market_signal_quality_report(
            start=start,
            end=end,
            ts_codes=codes,
            max_missing=max_missing,
            active_lag_days=active_lag_days,
        ),
        message="market signal quality checked",
    )

@router.post("/admin/timescale/market-signals/backfill/async", tags=["admin"])
def market_signal_backfill_async(payload: MarketSignalBackfillRequest, _: object = Depends(admin_user)):
    task = create_task_run(
        task_type="market.signal_backfill",
        payload={
            "days": payload.days,
            "max_symbols": payload.max_symbols,
            "ts_codes": payload.ts_codes,
            "include_fund_flow": payload.include_fund_flow,
            "include_dragon_tiger": payload.include_dragon_tiger,
            "include_hot_snapshot": payload.include_hot_snapshot,
            "align_to_quote_history_start": payload.align_to_quote_history_start,
            "fund_flow_workers": payload.fund_flow_workers,
            "dry_run": payload.dry_run,
        },
        idempotency_key=payload.idempotency_key,
        timeout_seconds=14400,
    )
    dispatch = None
    if task.get("status") == "queued":
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message="market signal backfill queued" if dispatch else "market signal backfill task exists",
    )

@router.get("/admin/news/governance-audit", tags=["admin"], responses={200: {"model": ApiEnvelope[NewsGovernanceAudit]}})
def news_governance_audit(include_timescale: bool = True, _: object = Depends(admin_user)):
    return success_response(
        data=build_news_governance_audit(include_timescale=include_timescale),
        message="news governance audit generated",
    )

@router.post("/admin/news/ingest-batches/{batch_id}/replay", tags=["admin"], responses={200: {"model": ApiEnvelope[NewsIngestReplayResult]}})
def admin_news_ingest_replay(
    batch_id: int,
    payload: NewsIngestReplayRequest,
    user: CurrentUser = Depends(admin_user),
):
    try:
        data = replay_news_ingest_batch(
            batch_id,
            dry_run=payload.dry_run,
            requested_by_user_id=user.id,
            account_id=payload.account_id,
            limit_per_source=payload.limit_per_source,
            ts_codes=payload.ts_codes,
            days=payload.days,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=data,
        message="news ingest replay generated" if payload.dry_run else "news ingest replay executed",
    )

@router.get("/admin/object-assets", tags=["admin"], responses={200: {"model": ApiEnvelope[ObjectAssetsResponse]}})
def admin_object_assets(
    object_type: str | None = None,
    storage_backend: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 100,
    _: object = Depends(admin_user),
):
    return success_response(
        data=list_object_assets(
            object_type=object_type,
            storage_backend=storage_backend,
            status=status,
            q=q,
            limit=limit,
        ),
        message="object assets listed",
    )

@router.get("/admin/news-object-refs", tags=["admin"], responses={200: {"model": ApiEnvelope[NewsObjectRefsResponse]}})
def admin_news_object_refs(
    news_id: int | None = None,
    object_type: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 100,
    _: object = Depends(admin_user),
):
    return success_response(
        data=list_news_object_refs(
            news_id=news_id,
            object_type=object_type,
            status=status,
            q=q,
            limit=limit,
        ),
        message="news object refs listed",
    )

@router.get("/admin/object-storage/status", tags=["admin"])
def admin_object_storage_status(_: CurrentUser = Depends(admin_user)):
    return success_response(
        data=object_storage_runtime_status(),
        message="object storage status",
    )

@router.get("/admin/analytics-store/status", tags=["admin"])
def admin_analytics_store_status(_: CurrentUser = Depends(admin_user)):
    return success_response(
        data=analytics_store_runtime_status(),
        message="analytics store status",
    )

@router.get("/admin/object-access-audits", tags=["admin"], responses={200: {"model": ApiEnvelope[ObjectAccessAuditsResponse]}})
def admin_object_access_audits(
    asset_id: int | None = None,
    actor_user_id: int | None = None,
    result: str | None = None,
    limit: int = 100,
    _: CurrentUser = Depends(admin_user),
):
    return success_response(
        data=list_object_access_audits(
            asset_id=asset_id,
            actor_user_id=actor_user_id,
            result=result,
            limit=limit,
        ),
        message="object access audits listed",
    )

def _object_asset_content_response(payload: dict, *, download: bool) -> Response:
    content_type = str(payload["content_type"])
    filename = str(payload["filename"])
    disposition = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}",
        "Cache-Control": "private, max-age=60",
        "X-Content-Type-Options": "nosniff",
    }
    if not download and content_type.startswith("text/html"):
        headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:;"
    content_length = payload.get("content_length")
    if isinstance(content_length, int) and not isinstance(content_length, bool) and content_length >= 0:
        headers["Content-Length"] = str(content_length)
    stream = payload["data"]
    if isinstance(stream, ManagedObjectStream):
        return _ManagedObjectStreamingResponse(stream, media_type=content_type, headers=headers)
    return StreamingResponse(stream, media_type=content_type, headers=headers)

def _read_object_asset_or_http(
    asset_id: int,
    *,
    actor_user_id: int,
    is_admin: bool,
    download: bool,
) -> Response:
    try:
        payload = read_object_asset_content(
            asset_id,
            actor_user_id=actor_user_id,
            is_admin=is_admin,
            action="download" if download else "preview",
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _object_asset_content_response(payload, download=download)

@router.get("/object-assets/{asset_id}/content", tags=["accounts"])
def user_object_asset_content(asset_id: int, download: bool = False, user: CurrentUser = Depends(current_user)):
    return _read_object_asset_or_http(
        asset_id,
        actor_user_id=user.id,
        is_admin=False,
        download=download,
    )

@router.get("/admin/object-assets/{asset_id}/content", tags=["admin"])
def admin_object_asset_content(asset_id: int, download: bool = False, user: CurrentUser = Depends(admin_user)):
    return _read_object_asset_or_http(
        asset_id,
        actor_user_id=user.id,
        is_admin=True,
        download=download,
    )

@router.get("/meta", tags=["health"], responses={200: {"model": ApiEnvelope[MetaPayload]}})
def system_meta():
    tushare_config = config_service.get_system_tushare_config()
    return success_response(
        data={
            "app_name": settings.app_name,
            "app_env": settings.app_env,
            "debug": settings.app_debug,
            "tushare_configured": bool(tushare_config.get("enabled") and tushare_config.get("has_token")),
            "llm_configured": bool(settings.llm_base_url and settings.llm_api_key and settings.llm_model),
            "llm_model": settings.llm_model or None,
            "notify_default_channels": [
                channel.strip()
                for channel in (settings.notify_default_channels or "").split(",")
                if channel.strip()
            ],
            "report_root": "reports",
        }
    )
