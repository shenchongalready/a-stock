from __future__ import annotations


from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src.api.auth_dependencies import admin_user, current_user
from src.api.response_models import (
    AUDIT_COVERAGE_NOTE,
    ApiEnvelope,
    ExternalCallAudit,
    LLMProfile,
    LLMProfileTestResult,
    OfficialLLMProvider,
    OkResult,
    TushareSystemConfig,
    TushareTestResult,
)
from src.infrastructure.llm_client import LLMClient, LLMClientError
from src.infrastructure.responses import success_response
from src.infrastructure.tushare_client import TushareClient, TushareClientError
from src.services.ops import config_service
from src.services.ops.auth_service import CurrentUser, require_action_confirmation


router = APIRouter()


class TushareConfigUpdateRequest(BaseModel):
    token: str | None = Field(default=None, max_length=500)
    api_url: str | None = Field(default=None, max_length=500)
    rate_per_minute: int | None = Field(default=None, ge=1, le=1000)
    min_interval_seconds: float | None = Field(default=None, ge=0, le=30)
    parallel_workers: int | None = Field(default=None, ge=1, le=16)
    verify_token_url: str | None = Field(default=None, max_length=500)
    mcp_url: str | None = Field(default=None, max_length=500)
    enabled: bool = True
    confirm: bool = False


class LLMProfileWriteRequest(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    provider: str = Field(default="OPENAI", max_length=80)
    provider_kind: str = Field(default="OFFICIAL", pattern="^(OFFICIAL|CUSTOM)$")
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)
    model: str | None = Field(default=None, max_length=160)
    enabled: bool = True
    is_default: bool = False
    timeout_seconds: int = Field(default=60, ge=5, le=300)
    max_retries: int = Field(default=2, ge=0, le=5)
    confirm: bool = False


@router.get("/config/llm/providers", tags=["config"], responses={200: {"model": ApiEnvelope[dict[str, OfficialLLMProvider]]}})
def llm_provider_registry_api(_: CurrentUser = Depends(current_user)):
    return success_response(data=config_service.official_llm_providers())


@router.get("/config/llm/profiles", tags=["config"], responses={200: {"model": ApiEnvelope[list[LLMProfile]]}})
def list_llm_profiles_api(user: CurrentUser = Depends(current_user)):
    return success_response(data=config_service.list_llm_profiles(user.id))


@router.post("/config/llm/profiles", tags=["config"], responses={200: {"model": ApiEnvelope[LLMProfile]}})
def create_llm_profile_api(payload: LLMProfileWriteRequest, user: CurrentUser = Depends(current_user)):
    try:
        require_action_confirmation(
            actor_user_id=user.id,
            action="config.llm_profile.create",
            confirmed=payload.confirm,
            details={"provider": payload.provider, "provider_kind": payload.provider_kind, "has_api_key": bool(payload.api_key)},
        )
        row = config_service.create_llm_profile(
            user_id=user.id,
            name=payload.name,
            provider=payload.provider,
            provider_kind=payload.provider_kind,
            base_url=payload.base_url,
            api_key=payload.api_key or "",
            model=payload.model,
            enabled=payload.enabled,
            is_default=payload.is_default,
            timeout_seconds=payload.timeout_seconds,
            max_retries=payload.max_retries,
        )
        return success_response(data=row, message="llm profile created")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/config/llm/profiles/{profile_id}", tags=["config"], responses={200: {"model": ApiEnvelope[LLMProfile]}})
def update_llm_profile_api(
    profile_id: int,
    payload: LLMProfileWriteRequest,
    user: CurrentUser = Depends(current_user),
):
    try:
        require_action_confirmation(
            actor_user_id=user.id,
            action="config.llm_profile.update",
            confirmed=payload.confirm,
            details={
                "profile_id": profile_id,
                "provider": payload.provider,
                "provider_kind": payload.provider_kind,
                "updates_secret": bool(payload.api_key),
            },
        )
        row = config_service.update_llm_profile(
            user_id=user.id,
            profile_id=profile_id,
            name=payload.name,
            provider=payload.provider,
            provider_kind=payload.provider_kind,
            base_url=payload.base_url,
            api_key=payload.api_key,
            model=payload.model,
            enabled=payload.enabled,
            is_default=payload.is_default,
            timeout_seconds=payload.timeout_seconds,
            max_retries=payload.max_retries,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="llm profile not found")
    return success_response(data=row, message="llm profile updated")


@router.delete("/config/llm/profiles/{profile_id}", tags=["config"], responses={200: {"model": ApiEnvelope[OkResult]}})
def delete_llm_profile_api(
    profile_id: int,
    confirm: bool = False,
    confirm_text: str | None = None,
    user: CurrentUser = Depends(current_user),
):
    try:
        profile = config_service.get_llm_profile_public(user_id=user.id, profile_id=profile_id)
        if profile is None:
            raise HTTPException(status_code=404, detail="llm profile not found")
        require_action_confirmation(
            actor_user_id=user.id,
            action="config.llm_profile.delete",
            confirmed=confirm,
            confirm_text=confirm_text,
            expected_text=profile["name"],
            details={"profile_id": profile_id, "expected_text_type": "profile_name"},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not config_service.delete_llm_profile(user_id=user.id, profile_id=profile_id):
        raise HTTPException(status_code=404, detail="llm profile not found")
    return success_response(data={"ok": True}, message="llm profile deleted")


@router.post("/config/llm/profiles/{profile_id}/default", tags=["config"], responses={200: {"model": ApiEnvelope[LLMProfile]}})
def set_default_llm_profile_api(profile_id: int, user: CurrentUser = Depends(current_user)):
    row = config_service.set_default_llm_profile(user_id=user.id, profile_id=profile_id)
    if row is None:
        raise HTTPException(status_code=404, detail="llm profile not found")
    return success_response(data=row, message="default llm profile updated")


@router.post("/config/llm/profiles/{profile_id}/test", tags=["config"], responses={200: {"model": ApiEnvelope[LLMProfileTestResult]}})
def test_llm_profile_api(profile_id: int, user: CurrentUser = Depends(current_user)):
    runtime = config_service.get_llm_runtime_profile(user.id, profile_id)
    if not runtime:
        raise HTTPException(status_code=404, detail="llm profile not found or api key missing")
    try:
        client = LLMClient(
            base_url=runtime["base_url"],
            api_key=runtime["api_key"],
            model=runtime["model"],
            timeout=int(runtime["timeout_seconds"]),
            max_retries=0,
        )
        result = client.chat(
            messages=[{"role": "user", "content": "请只回复 OK，用于连接测试。"}],
            max_tokens=10,
            metering_context={
                "feature": "llm_profile_test",
                "task_type": "llm_profile_test",
                "user_id": user.id,
                "metadata": {"profile_id": profile_id},
            },
        )
    except LLMClientError as exc:
        row = config_service.mark_llm_profile_test(
            user_id=user.id,
            profile_id=profile_id,
            status="FAIL",
            error_message=str(exc),
        )
        return success_response(data={"profile": row, "ok": False, "error": str(exc)}, message="llm test failed")
    row = config_service.mark_llm_profile_test(user_id=user.id, profile_id=profile_id, status="OK")
    return success_response(
        data={
            "profile": row,
            "ok": True,
            "provider": result.provider,
            "model": result.model,
            "latency_ms": result.latency_ms,
        },
        message="llm test ok",
    )


@router.get("/config/system/tushare", tags=["config"], responses={200: {"model": ApiEnvelope[TushareSystemConfig]}})
def get_system_tushare_config_api(_: CurrentUser = Depends(current_user)):
    return success_response(data=config_service.get_system_tushare_config())


@router.put("/admin/config/system/tushare", tags=["config"], responses={200: {"model": ApiEnvelope[TushareSystemConfig]}})
def update_system_tushare_config_api(
    payload: TushareConfigUpdateRequest,
    actor: CurrentUser = Depends(admin_user),
):
    try:
        require_action_confirmation(
            actor_user_id=actor.id,
            action="config.system_tushare.update",
            confirmed=payload.confirm,
            details={
                "api_url": payload.api_url,
                "has_new_token": bool(payload.token),
                "rate_per_minute": payload.rate_per_minute,
                "parallel_workers": payload.parallel_workers,
                "enabled": payload.enabled,
            },
        )
        row = config_service.upsert_system_tushare_config(
            actor_user_id=actor.id,
            token=payload.token,
            api_url=payload.api_url,
            rate_per_minute=payload.rate_per_minute,
            min_interval_seconds=payload.min_interval_seconds,
            parallel_workers=payload.parallel_workers,
            verify_token_url=payload.verify_token_url,
            mcp_url=payload.mcp_url,
            enabled=payload.enabled,
        )
        return success_response(data=row, message="tushare config updated")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/admin/config/system/tushare/test", tags=["config"], responses={200: {"model": ApiEnvelope[TushareTestResult]}})
def test_system_tushare_config_api(_: CurrentUser = Depends(admin_user)):
    runtime = config_service.get_system_tushare_runtime_config()
    if not runtime.get("token"):
        row = config_service.mark_system_tushare_test("FAIL", "Tushare token missing")
        return success_response(data={"config": row, "ok": False, "error": "Tushare token missing"})
    try:
        client = TushareClient(
            token=runtime["token"],
            api_url=runtime["api_url"],
            timeout=30,
        )
        rows = client.trade_cal(start_date=config_service.utcnow().date(), end_date=config_service.utcnow().date())
    except TushareClientError as exc:
        row = config_service.mark_system_tushare_test("FAIL", str(exc))
        return success_response(data={"config": row, "ok": False, "error": str(exc)}, message="tushare test failed")
    row = config_service.mark_system_tushare_test("OK")
    return success_response(data={"config": row, "ok": True, "sample_size": len(rows)}, message="tushare test ok")


@router.get("/config/external-call-audits", tags=["config"], responses={200: {"model": ApiEnvelope[list[ExternalCallAudit]]}})
def list_external_call_audits_api(
    limit: int = Query(default=50, ge=1, le=200),
    task_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    response = success_response(
        data=config_service.list_external_call_audits(
            user_id=user.id,
            limit=limit,
            task_type=task_type,
            status=status,
        )
    )
    # 观测性维:片面覆盖诚实标——envelope 顶层 meta(additive·data 仍为 list 不破形)
    response["meta"] = {"coverage_note": AUDIT_COVERAGE_NOTE}
    return response
