from fastapi import APIRouter, HTTPException, Query

from src.api.response_models import ApiEnvelope, TechnicalIndicators, TechnicalSignals
from src.domain.schemas import BacktestMaCrossRequest, BacktestRsiRequest
from src.infrastructure.responses import success_response
from src.services.stock.backtest_service import backtest_ma_cross, backtest_rsi
from src.services.stock.technical_service import compute_indicators, detect_signals


router = APIRouter()


@router.get("/technical/{ts_code}/indicators", tags=["technical"], responses={200: {"model": ApiEnvelope[TechnicalIndicators]}})
def technical_indicators_api(
    ts_code: str,
    limit: int = Query(default=250, ge=30, le=2000),
):
    return success_response(data=compute_indicators(ts_code=ts_code, limit=limit))


@router.get("/technical/{ts_code}/signals", tags=["technical"], responses={200: {"model": ApiEnvelope[TechnicalSignals]}})
def technical_signals_api(
    ts_code: str,
    limit: int = Query(default=250, ge=30, le=2000),
):
    return success_response(data=detect_signals(ts_code=ts_code, limit=limit))


@router.post("/backtest/ma-cross", tags=["backtest"])
def backtest_ma_cross_api(payload: BacktestMaCrossRequest):
    if payload.fast >= payload.slow:
        raise HTTPException(status_code=400, detail="fast must be smaller than slow")
    return success_response(
        data=backtest_ma_cross(
            ts_code=payload.ts_code,
            fast=payload.fast,
            slow=payload.slow,
            start=payload.start,
            end=payload.end,
            limit=payload.limit,
        ),
        message="ma_cross backtest done",
    )


@router.post("/backtest/rsi", tags=["backtest"])
def backtest_rsi_api(payload: BacktestRsiRequest):
    if payload.oversold >= payload.overbought:
        raise HTTPException(status_code=400, detail="oversold must be smaller than overbought")
    return success_response(
        data=backtest_rsi(
            ts_code=payload.ts_code,
            period=payload.period,
            oversold=payload.oversold,
            overbought=payload.overbought,
            start=payload.start,
            end=payload.end,
            limit=payload.limit,
        ),
        message="rsi backtest done",
    )
