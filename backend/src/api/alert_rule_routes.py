from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src.api.auth_dependencies import current_user
from src.api.response_models import (
    ActionQueueItem,
    ActionQueueListResponse,
    AlertRule,
    AlertRuleListResponse,
    AlertTriggerListResponse,
    ApiEnvelope,
)
from src.infrastructure.responses import success_response
from src.services import alert_rule_service as service
from src.services.alert_rule.action_state import ActionQueueStateConflict
from src.services.ops.auth_service import CurrentUser


router = APIRouter(tags=["alert-rules"])


class AlertRuleCreate(BaseModel):
    ts_code: str = Field(min_length=5, max_length=24)
    rule_type: str = Field(min_length=1, max_length=80)
    comparator: str | None = Field(default=None, max_length=8)
    # Service-level terminal validation owns rule-type-specific 400 semantics.
    threshold_value: Decimal | str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    trade_plan_id: int | None = None
    account_id: int | None = None
    portfolio_id: int | None = None
    stock_name: str | None = Field(default=None, max_length=160)
    cooldown_seconds: int = Field(default=3600, ge=0, le=86400)
    notify_channels: str | None = Field(default=None, max_length=240)
    valid_until: date | None = None
    status: str | None = Field(default="ACTIVE", max_length=40)


class AlertRuleUpdate(BaseModel):
    status: str | None = Field(default=None, max_length=40)
    comparator: str | None = Field(default=None, max_length=8)
    threshold_value: Decimal | str | None = None
    params: dict[str, Any] | None = None
    cooldown_seconds: int | None = Field(default=None, ge=0, le=86400)
    notify_channels: str | None = Field(default=None, max_length=240)
    valid_until: date | None = None


class ActionResolveRequest(BaseModel):
    status: str


@router.post("/alert-rules", responses={200: {"model": ApiEnvelope[AlertRule]}})
def create_alert_rule_api(payload: AlertRuleCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.create_alert_rule(user.id, payload.model_dump()), "alert rule created")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/alert-rules", responses={200: {"model": ApiEnvelope[AlertRuleListResponse]}})
def list_alert_rules_api(
    status: str | None = Query(default=None),
    ts_code: str | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.list_alert_rules(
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


@router.get("/alert-rules/{rule_id}", responses={200: {"model": ApiEnvelope[AlertRule]}})
def get_alert_rule_api(rule_id: int, user: CurrentUser = Depends(current_user)):
    return success_response(service.get_alert_rule(user.id, rule_id))


@router.patch("/alert-rules/{rule_id}", responses={200: {"model": ApiEnvelope[AlertRule]}})
def update_alert_rule_api(rule_id: int, payload: AlertRuleUpdate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.update_alert_rule(user.id, rule_id, payload.model_dump(exclude_unset=True)),
            "alert rule updated",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/alert-rules/{rule_id}", responses={200: {"model": ApiEnvelope[AlertRule]}})
def delete_alert_rule_api(rule_id: int, user: CurrentUser = Depends(current_user)):
    return success_response(service.delete_alert_rule(user.id, rule_id), "alert rule deleted")


@router.get("/alert-rules/{rule_id}/triggers", responses={200: {"model": ApiEnvelope[AlertTriggerListResponse]}})
def list_alert_triggers_api(
    rule_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(current_user),
):
    return success_response(service.list_alert_triggers(user.id, rule_id, limit=limit, offset=offset))


@router.get("/action-queue", responses={200: {"model": ApiEnvelope[ActionQueueListResponse]}})
def list_action_queue_api(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    group_by: str | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    # K-3:group_by=lifecycle → {groups:[{key,count,top×3}]};无 group_by 保持现有 flat 响应(不破旧调用)
    if group_by is not None:
        if group_by != "lifecycle":
            raise HTTPException(status_code=400, detail="group_by must be 'lifecycle'")
        return success_response(service.list_action_queue_grouped(user.id))
    try:
        return success_response(service.list_action_queue(user.id, status=status, limit=limit, offset=offset))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/action-queue/{action_id}/ack", responses={200: {"model": ApiEnvelope[ActionQueueItem]}})
def ack_action_queue_api(action_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.ack_action_queue(user.id, action_id), "action acknowledged")
    except ActionQueueStateConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail()) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/action-queue/{action_id}/resolve", responses={200: {"model": ApiEnvelope[ActionQueueItem]}})
def resolve_action_queue_api(action_id: int, payload: ActionResolveRequest, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.resolve_action_queue(user.id, action_id, payload.status), "action resolved")
    except ActionQueueStateConflict as exc:
        raise HTTPException(status_code=409, detail=exc.detail()) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
