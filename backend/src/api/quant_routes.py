from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth_dependencies import current_user
from src.api.response_models import (
    ApiEnvelope,
    QuantBacktestRunLookup,
    QuantBacktestRunPage,
    QuantFactorCatalog,
    QuantFactorValidationHistory,
    TaskRunEnqueueResponse,
)
from src.domain.schemas import QuantBacktestRunRequest, QuantFactorBenchRequest
from src.infrastructure.responses import success_response
from src.quant.factors.registry import FactorRegistryError
from src.services.account.account_workspace_service import assert_account_owned
from src.services.factor.factor_bench_control import FactorBenchInFlight
from src.services.factor.factor_validation_history_service import read_factor_validation_history
from src.services.ops.auth_service import CurrentUser
from src.services.factor.factor_zoo_service import enqueue_factor_bench, factor_catalog
from src.services.stock.quant_backtest_service import (
    enqueue_backtest_run,
    get_backtest_run_creator,
    get_backtest_run_or_task,
    list_backtest_runs_page,
    list_user_backtest_run_ids,
)


router = APIRouter()


@router.get("/quant/factors", tags=["quant"], responses={200: {"model": ApiEnvelope[QuantFactorCatalog]}})
def list_quant_factors_api(
    zoo: str | None = Query(default=None),
    guard_status: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
):
    return success_response(data=factor_catalog(zoo=zoo, guard_status=guard_status, limit=limit, offset=offset))


@router.get(
    "/quant/factors/{factor_id}/validation",
    tags=["quant"],
    responses={200: {"model": ApiEnvelope[QuantFactorValidationHistory]}},
)
def get_quant_factor_validation_api(
    factor_id: str,
    horizon_days: int = Query(default=20, ge=1, le=120),
    window_days: int = Query(default=365, ge=60, le=3650),
    quantiles: int = Query(default=5, ge=2, le=10),
    min_samples_per_date: int = Query(default=20, ge=2, le=1000),
):
    try:
        result = read_factor_validation_history(
            factor_id,
            horizon_days=horizon_days,
            window_days=window_days,
            quantiles=quantiles,
            min_samples_per_date=min_samples_per_date,
        )
    except FactorRegistryError as exc:
        raise HTTPException(status_code=404, detail=f"factor not found: {factor_id}") from exc
    return success_response(data=result)


@router.post("/quant/factors/bench", tags=["quant"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def bench_quant_factors_api(
    payload: QuantFactorBenchRequest,
    user: CurrentUser = Depends(current_user),
):
    if payload.account_id is not None:
        assert_account_owned(user.id, payload.account_id)
    try:
        result = enqueue_factor_bench(
            payload=payload.model_dump(),
            created_by_user_id=user.id,
            account_id=payload.account_id,
            idempotency_key=f"user:{user.id}:{payload.idempotency_key}" if payload.idempotency_key else None,
            dispatch=payload.dispatch,
        )
    except FactorBenchInFlight as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(data=result, message="factor bench queued" if result.get("dispatch") else "factor bench task exists")


@router.post("/quant/backtest/runs", tags=["quant"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def create_quant_backtest_run_api(
    payload: QuantBacktestRunRequest,
    user: CurrentUser = Depends(current_user),
):
    if payload.account_id is not None:
        assert_account_owned(user.id, payload.account_id)
    try:
        result = enqueue_backtest_run(
            payload=payload.model_dump(),
            created_by_user_id=user.id,
            account_id=payload.account_id,
            idempotency_key=f"user:{user.id}:{payload.idempotency_key}" if payload.idempotency_key else None,
            dispatch=payload.dispatch,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(data=result, message="backtest run queued" if result.get("dispatch") else "backtest task exists")


# 列表端点在 /{run_id} 之前注册;路径「无段 /runs」vs「有段 /runs/{run_id}」FastAPI 不冲突,顺序无所谓、此处仅为可读。
# CA3 BE-P0-01(2026-07-17·沿革:原裁「ts_backtest_runs 无 user_id 故无需 per-user 校验」——
# 安全审查反转:回测=用户研究数据·跨用户可枚举读=泄漏):list/detail 都挂 current_user;
# run 属主经产出 task 反查(result->>'run_id');非属主 404(不泄存在性·对齐 /tasks/{id} 口径:
# 无主行 int(None or 0)!=user.id=非 admin 不可见·admin 全见)。
@router.get("/quant/backtest/runs", tags=["quant"], responses={200: {"model": ApiEnvelope[QuantBacktestRunPage]}})
def list_quant_backtest_runs_api(
    ts_code: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(current_user),
):
    run_ids = None if user.is_admin else list_user_backtest_run_ids(user.id)
    return success_response(
        data=list_backtest_runs_page(ts_code=ts_code, status=status, limit=limit, offset=offset, run_ids=run_ids)
    )


@router.get("/quant/backtest/runs/{run_id}", tags=["quant"], responses={200: {"model": ApiEnvelope[QuantBacktestRunLookup]}})
def get_quant_backtest_run_api(run_id: str, user: CurrentUser = Depends(current_user)):
    result = get_backtest_run_or_task(run_id)
    if result is None:
        raise HTTPException(status_code=404, detail="backtest run not found")
    task = result.get("task")
    owner = task.get("created_by_user_id") if task is not None else get_backtest_run_creator(run_id)
    if not user.is_admin and int(owner or 0) != user.id:
        raise HTTPException(status_code=404, detail="backtest run not found")  # 非属主 404 不泄存在性
    return success_response(data=result)
