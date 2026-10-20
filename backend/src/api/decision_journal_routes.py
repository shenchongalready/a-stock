from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from src.api.auth_dependencies import current_user
from src.api.response_models import (
    ApiEnvelope,
    DecisionJournalSummary,
    TradePlan,
    TradePlanListResponse,
)
from src.infrastructure.responses import success_response
from src.services.ops import decision_journal_service as service
from src.services.ops.auth_service import CurrentUser


router = APIRouter(tags=["trade-plans"])


def _position_pct_exceeds_one(value: Any) -> bool:
    if value is None:
        return False
    try:
        return Decimal(str(value)) > Decimal("1")
    except (InvalidOperation, TypeError, ValueError):
        return False


def _reject_position_pct_over_one(data: Any) -> Any:
    if isinstance(data, dict) and _position_pct_exceeds_one(data.get("position_pct")):
        raise HTTPException(status_code=400, detail="position_pct must be a decimal ratio between 0 and 1")
    return data


class TradePlanCreate(BaseModel):
    ts_code: str = Field(min_length=5, max_length=24)
    direction: str = Field(pattern="^(BUY|SELL|ADD|REDUCE|buy|sell|add|reduce)$")
    # BE-018(2026-07-16):source_report_id 恒 report_documents.id(新体系权威);
    # source_legacy_report_id 承接旧缓存的 reports.id(影子映射归一)。二选一必填·
    # 都传=冲突 422(★不做两段猜查:id_collisions=8·同值双行猜必错)。
    source_report_id: int | None = None
    source_legacy_report_id: int | None = None
    source_recommendation_id: int | None = None
    account_id: int | None = None
    portfolio_id: int | None = None
    stock_name: str | None = Field(default=None, max_length=160)
    citations: list[dict[str, Any]] | dict[str, Any] | None = None
    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    plan_price: Decimal | None = Field(default=None, ge=0)
    position_pct: Decimal | None = Field(default=None, ge=0, le=1)
    position_shares: Decimal | None = Field(default=None, ge=0)
    stop_loss_price: Decimal | None = Field(default=None, ge=0)
    take_profit_price: Decimal | None = Field(default=None, ge=0)
    valid_until: date | None = None
    rationale: str | None = None
    status: str | None = Field(default="DRAFT", pattern="^(DRAFT|ACTIVE|draft|active)$")

    @model_validator(mode="before")
    @classmethod
    def reject_position_pct_over_one(cls, data: Any) -> Any:
        return _reject_position_pct_over_one(data)

    @model_validator(mode="after")
    def exactly_one_source_id(self) -> "TradePlanCreate":
        if self.source_report_id is not None and self.source_legacy_report_id is not None:
            raise ValueError("source_report_id and source_legacy_report_id are mutually exclusive")
        if self.source_report_id is None and self.source_legacy_report_id is None:
            raise ValueError("one of source_report_id or source_legacy_report_id is required")
        return self


class TradePlanUpdate(BaseModel):
    status: str | None = Field(default=None, pattern="^(DRAFT|ACTIVE|QUEUED|FILLED|EXPIRED|ABANDONED|draft|active|queued|filled|expired|abandoned)$")
    plan_price: Decimal | None = Field(default=None, ge=0)
    position_pct: Decimal | None = Field(default=None, ge=0, le=1)
    position_shares: Decimal | None = Field(default=None, ge=0)
    stop_loss_price: Decimal | None = Field(default=None, ge=0)
    take_profit_price: Decimal | None = Field(default=None, ge=0)
    valid_until: date | None = None
    rationale: str | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_position_pct_over_one(cls, data: Any) -> Any:
        return _reject_position_pct_over_one(data)


class LinkTradeRequest(BaseModel):
    trade_id: int


@router.post("/trade-plans", responses={200: {"model": ApiEnvelope[TradePlan]}})
def create_trade_plan_api(payload: TradePlanCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.create_trade_plan(user.id, payload.model_dump()), "trade plan created")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/trade-plans", responses={200: {"model": ApiEnvelope[TradePlanListResponse]}})
def list_trade_plans_api(
    status: str | None = Query(default=None),
    ts_code: str | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.list_trade_plans(
                user.id,
                status=status,
                ts_code=ts_code,
                portfolio_id=portfolio_id,
                limit=limit,
                offset=offset,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/trade-plans/{plan_id}", responses={200: {"model": ApiEnvelope[TradePlan]}})
def get_trade_plan_api(plan_id: int, user: CurrentUser = Depends(current_user)):
    return success_response(service.get_trade_plan(user.id, plan_id))


@router.patch("/trade-plans/{plan_id}")
def update_trade_plan_api(plan_id: int, payload: TradePlanUpdate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.update_trade_plan(user.id, plan_id, payload.model_dump(exclude_unset=True)),
            "trade plan updated",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/trade-plans/{plan_id}/link-trade", responses={200: {"model": ApiEnvelope[TradePlan]}})
def link_trade_plan_api(plan_id: int, payload: LinkTradeRequest, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.link_trade(user.id, plan_id, payload.trade_id), "trade plan linked")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class TradePlanConfirmRequest(BaseModel):
    # K-6:simulate 唯一合法;execute 字段收下但真值即 400(★红线焊后端·见 confirm 服务)
    simulate: bool = True
    execute: bool = False
    price: Decimal | None = Field(default=None, gt=0)
    stop_loss_price: Decimal | None = Field(default=None, gt=0)
    take_profit_price: Decimal | None = Field(default=None, gt=0)


@router.post("/trade-plans/{plan_id}/confirm", responses={200: {"model": ApiEnvelope[dict]}})
def confirm_trade_plan_api(plan_id: int, payload: TradePlanConfirmRequest, user: CurrentUser = Depends(current_user)):
    """K-6 确认执行·仅模拟:execute:true → 400(零真实下单分支);响应恒 simulated:true。
    真实成交走券商侧 + link-trade 记账(契约 CONTRACT-FINAL K-6)。"""
    from src.services.ops.trade_plan_confirm_service import confirm_trade_plan_simulation

    try:
        result = confirm_trade_plan_simulation(user.id, plan_id, payload.model_dump())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(data=result, message="trade plan confirm simulated")


@router.get("/decision-journal", responses={200: {"model": ApiEnvelope[DecisionJournalSummary]}})
def decision_journal_api(
    ts_code: str | None = Query(default=None),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.decision_journal(
                user.id,
                ts_code=ts_code,
                start_date=start_date.isoformat() if start_date else None,
                end_date=end_date.isoformat() if end_date else None,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
