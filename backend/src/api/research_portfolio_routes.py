from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src.api.auth_dependencies import current_user
from src.api.response_models import (
    ApiEnvelope,
    DeletedResult,
    ResearchPortfolio,
    ResearchPortfolioBacktest,
    ResearchPortfolioCompare,
    ResearchPortfolioPosition,
    ResearchPortfolioRebalanceDraft,
    ResearchPortfolioRiskBudget,
    ResearchPortfolioShare,
    RevokedResult,
    SharedResearchPortfolio,
)
from src.infrastructure.responses import success_response
from src.services import research_portfolio_service as service
from src.services.ops.auth_service import CurrentUser

router = APIRouter(prefix="/research-portfolios", tags=["research-portfolios"])

class ResearchPortfolioCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    portfolio_type: str = Field(default="TARGET", pattern="^(TARGET|SIMULATION|SNAPSHOT|target|simulation|snapshot)$")
    source_account_id: int | None = None
    benchmark: str | None = Field(default=None, max_length=80)
    currency: str = Field(default="CNY", max_length=16)
    description: str | None = None
    constraints: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

class ResearchPortfolioUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    benchmark: str | None = Field(default=None, max_length=80)
    currency: str | None = Field(default=None, max_length=16)
    description: str | None = None
    constraints: dict[str, Any] | None = None
    status: str | None = Field(default=None, pattern="^(ACTIVE|ARCHIVED|active|archived)$")

class ResearchPositionUpsert(BaseModel):
    ts_code: str = Field(min_length=5, max_length=24)
    stock_name: str | None = Field(default=None, max_length=160)
    target_weight: Decimal = Field(default=Decimal("0"), ge=0)
    quantity: Decimal | None = Field(default=None, ge=0)
    avg_cost: Decimal | None = Field(default=None, ge=0)
    snapshot_price: Decimal | None = Field(default=None, ge=0)
    market_value: Decimal | None = Field(default=None, ge=0)
    note: str | None = None
    source: str = Field(default="MANUAL", max_length=40)
    metadata: dict[str, Any] = Field(default_factory=dict)

class ResearchPositionBulkUpsert(BaseModel):
    rows: list[ResearchPositionUpsert] = Field(default_factory=list, max_length=300)

class AccountSnapshotCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    account_id: int | None = None
    benchmark: str | None = Field(default=None, max_length=80)
    description: str | None = None

class PositionSuggestionTargetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    account_id: int | None = None
    benchmark: str | None = Field(default=None, max_length=80)
    description: str | None = None
    target_mode: str = Field(default="HIGH", pattern="^(LOW|MID|HIGH|low|mid|high)$")

class ResearchPortfolioShareCreate(BaseModel):
    username_or_email: str = Field(min_length=1, max_length=240)
    note: str | None = None

class ResearchPortfolioCopyRequest(BaseModel):
    name: str | None = Field(default=None, max_length=160)

class ResearchPortfolioBacktestRequest(BaseModel):
    start: date | None = None
    end: date | None = None
    days: int = Field(default=250, ge=20, le=1500)

def _not_found(exc: LookupError) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))

@router.get("", responses={200: {"model": ApiEnvelope[list[ResearchPortfolio]]}})
def list_research_portfolios_api(user: CurrentUser = Depends(current_user)):
    return success_response(service.list_research_portfolios(user.id))

@router.post("", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def create_research_portfolio_api(payload: ResearchPortfolioCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.create_research_portfolio(user.id, payload.model_dump()),
            "research portfolio created",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.put("/{portfolio_id}", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def update_research_portfolio_api(
    portfolio_id: int,
    payload: ResearchPortfolioUpdate,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.update_research_portfolio(user.id, portfolio_id, payload.model_dump(exclude_unset=True)),
            "research portfolio updated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.delete("/{portfolio_id}", responses={200: {"model": ApiEnvelope[DeletedResult]}})
def delete_research_portfolio_api(portfolio_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.delete_research_portfolio(user.id, portfolio_id), "research portfolio deleted")
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/{portfolio_id}/archive", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def archive_research_portfolio_api(portfolio_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.archive_research_portfolio(user.id, portfolio_id), "research portfolio archived")
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/from-account-snapshot", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def create_account_snapshot_api(payload: AccountSnapshotCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.create_snapshot_from_account(
                user.id,
                account_id=payload.account_id,
                name=payload.name,
                benchmark=payload.benchmark,
                description=payload.description,
            ),
            "research portfolio snapshot created",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/from-position-suggestions", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def create_position_suggestion_target_api(
    payload: PositionSuggestionTargetCreate,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.create_target_from_position_suggestions(
                user.id,
                account_id=payload.account_id,
                name=payload.name,
                benchmark=payload.benchmark,
                description=payload.description,
                target_mode=payload.target_mode,
            ),
            "research portfolio target created from position suggestions",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/shared-with-me", responses={200: {"model": ApiEnvelope[list[SharedResearchPortfolio]]}})
def list_shared_research_portfolios_api(user: CurrentUser = Depends(current_user)):
    return success_response(service.list_shared_with_me(user.id))

@router.post("/shares/{share_id}/copy", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def copy_shared_research_portfolio_api(
    share_id: int,
    payload: ResearchPortfolioCopyRequest,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.copy_shared_research_portfolio(user.id, share_id, name=payload.name),
            "shared research portfolio copied",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.delete("/shares/{share_id}", responses={200: {"model": ApiEnvelope[RevokedResult]}})
def revoke_research_portfolio_share_api(share_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.revoke_research_portfolio_share(user.id, share_id),
            "research portfolio share revoked",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/{portfolio_id}", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def get_research_portfolio_api(portfolio_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.get_research_portfolio(user.id, portfolio_id))
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/{portfolio_id}/copy", responses={200: {"model": ApiEnvelope[ResearchPortfolio]}})
def copy_research_portfolio_api(
    portfolio_id: int,
    payload: ResearchPortfolioCopyRequest,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.copy_research_portfolio(user.id, portfolio_id, name=payload.name),
            "research portfolio copied",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/{portfolio_id}/shares", responses={200: {"model": ApiEnvelope[list[ResearchPortfolioShare]]}})
def list_research_portfolio_shares_api(portfolio_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.list_portfolio_shares(user.id, portfolio_id))
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/{portfolio_id}/shares", responses={200: {"model": ApiEnvelope[ResearchPortfolioShare]}})
def share_research_portfolio_api(
    portfolio_id: int,
    payload: ResearchPortfolioShareCreate,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.share_research_portfolio(
                user.id,
                portfolio_id,
                username_or_email=payload.username_or_email,
                note=payload.note,
            ),
            "research portfolio shared",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.put("/{portfolio_id}/positions", responses={200: {"model": ApiEnvelope[ResearchPortfolioPosition]}})
def upsert_research_position_api(
    portfolio_id: int,
    payload: ResearchPositionUpsert,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.upsert_research_position(user.id, portfolio_id, payload.model_dump()),
            "research portfolio position saved",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.delete("/{portfolio_id}/positions/{ts_code}", responses={200: {"model": ApiEnvelope[DeletedResult]}})
def delete_research_position_api(
    portfolio_id: int,
    ts_code: str,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.delete_research_position(user.id, portfolio_id, ts_code),
            "research portfolio position deleted",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/{portfolio_id}/compare", responses={200: {"model": ApiEnvelope[ResearchPortfolioCompare]}})
def compare_research_portfolio_api(
    portfolio_id: int,
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.compare_to_account(user.id, portfolio_id, account_id=account_id, realtime=realtime)
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/{portfolio_id}/backtest", responses={200: {"model": ApiEnvelope[ResearchPortfolioBacktest]}})
def backtest_research_portfolio_api(
    portfolio_id: int,
    payload: ResearchPortfolioBacktestRequest,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.backtest_research_portfolio(
                user.id,
                portfolio_id,
                start=payload.start,
                end=payload.end,
                days=payload.days,
            ),
            "research portfolio backtest completed",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/{portfolio_id}/rebalance-draft", responses={200: {"model": ApiEnvelope[ResearchPortfolioRebalanceDraft]}})
def research_portfolio_rebalance_draft_api(
    portfolio_id: int,
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    lot_size: int = Query(default=100, ge=1, le=1000),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.generate_rebalance_draft(
                user.id,
                portfolio_id,
                account_id=account_id,
                realtime=realtime,
                lot_size=lot_size,
            ),
            "research portfolio rebalance draft generated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/{portfolio_id}/risk-budget", responses={200: {"model": ApiEnvelope[ResearchPortfolioRiskBudget]}})
def research_portfolio_risk_budget_api(
    portfolio_id: int,
    days: int = Query(default=250, ge=20, le=1500),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.assess_risk_budget(user.id, portfolio_id, days=days),
            "research portfolio risk budget assessed",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
