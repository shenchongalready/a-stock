from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from src.api.auth_dependencies import admin_user, current_user
from src.config.settings import settings
from src.api.response_models import (
    ApiEnvelope,
    ApiTokenRow,
    AuditLogRow,
    AuthSessionRow,
    AuthStatus,
    AuthUser,
    InviteRow,
    LoginResult,
    OkResult,
    PasswordResetCodeRow,
    PasswordResetConsumeResult,
)
from src.infrastructure.responses import success_response
from src.services.ops import auth_service
from src.services.ops.auth_service import AUTH_COOKIE_NAME, CSRF_COOKIE_NAME, CurrentUser


router = APIRouter()


class BootstrapAdminRequest(BaseModel):
    username: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=8, max_length=200)
    email: str | None = Field(default=None, max_length=240)
    display_name: str | None = Field(default=None, max_length=160)


class RegisterRequest(BaseModel):
    invite_code: str = Field(min_length=10)
    username: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=8, max_length=200)
    email: str | None = Field(default=None, max_length=240)
    display_name: str | None = Field(default=None, max_length=160)


class LoginRequest(BaseModel):
    username_or_email: str = Field(min_length=1, max_length=240)
    password: str = Field(min_length=1, max_length=200)


class InviteCreateRequest(BaseModel):
    label: str | None = Field(default=None, max_length=160)
    max_uses: int = Field(default=1, ge=1, le=100)
    expires_in_days: int | None = Field(default=7, ge=1, le=365)


class ApiTokenCreateRequest(BaseModel):
    name: str = Field(default="API Token", max_length=160)
    scopes: list[str] | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    confirm: bool = False


class UserStatusRequest(BaseModel):
    status: str = Field(pattern="^(ACTIVE|DISABLED)$")
    confirm: bool = False
    confirm_text: str | None = Field(default=None, max_length=160)


class PasswordResetCreateRequest(BaseModel):
    user_id: int
    expires_in_minutes: int = Field(default=30, ge=5, le=1440)
    confirm: bool = False
    confirm_text: str | None = Field(default=None, max_length=160)


class PasswordResetConsumeRequest(BaseModel):
    reset_code: str = Field(min_length=10)
    new_password: str = Field(min_length=8, max_length=200)


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else None


def _user_agent(request: Request) -> str | None:
    value = request.headers.get("user-agent")
    if not value:
        return None
    return value[:500]


def _set_session_cookie(response: Response, login_result: dict[str, Any]) -> None:
    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=login_result["session_token"],
        max_age=int(login_result["cookie_max_age"]),
        httponly=True,
        secure=settings.app_env.lower() == "production",
        samesite="lax",
        path="/",
    )


@router.get("/auth/status", tags=["auth"], responses={200: {"model": ApiEnvelope[AuthStatus]}})
def auth_status_api():
    return success_response(data=auth_service.auth_status())


@router.post("/auth/bootstrap-admin", tags=["auth"], responses={200: {"model": ApiEnvelope[AuthUser]}})
def bootstrap_admin_api(payload: BootstrapAdminRequest):
    try:
        user = auth_service.bootstrap_admin(
            username=payload.username,
            password=payload.password,
            email=payload.email,
            display_name=payload.display_name,
        )
        return success_response(data=user, message="admin bootstrapped")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/register", tags=["auth"], responses={200: {"model": ApiEnvelope[AuthUser]}})
def register_api(payload: RegisterRequest, request: Request):
    try:
        user = auth_service.register_user(
            invite_code=payload.invite_code,
            username=payload.username,
            password=payload.password,
            email=payload.email,
            display_name=payload.display_name,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return success_response(data=user, message="registered")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/auth/login", tags=["auth"], responses={200: {"model": ApiEnvelope[LoginResult]}})
def login_api(payload: LoginRequest, request: Request, response: Response):
    try:
        result = auth_service.login(
            username_or_email=payload.username_or_email,
            password=payload.password,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    _set_session_cookie(response, result)
    return success_response(data={"user": result["user"], "session": result["session"]}, message="logged in")


@router.post("/auth/logout", tags=["auth"], responses={200: {"model": ApiEnvelope[OkResult]}})
def logout_api(request: Request, response: Response, user: CurrentUser = Depends(current_user)):
    session_token = request.cookies.get(AUTH_COOKIE_NAME)
    auth_service.logout(session_token=session_token, actor_user_id=user.id)
    response.delete_cookie(AUTH_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")
    return success_response(data={"ok": True}, message="logged out")


@router.post("/auth/logout-all", tags=["auth"])
def logout_all_api(response: Response, user: CurrentUser = Depends(current_user)):
    result = auth_service.logout_all_sessions(user_id=user.id, actor_user_id=user.id)
    response.delete_cookie(AUTH_COOKIE_NAME, path="/")
    response.delete_cookie(CSRF_COOKIE_NAME, path="/")
    return success_response(data=result, message="logged out all sessions")


@router.get("/auth/me", tags=["auth"], responses={200: {"model": ApiEnvelope[AuthUser]}})
def me_api(user: CurrentUser = Depends(current_user)):
    return success_response(data=auth_service.me(user))


@router.get("/auth/sessions", tags=["auth"], responses={200: {"model": ApiEnvelope[list[AuthSessionRow]]}})
def sessions_api(user: CurrentUser = Depends(current_user)):
    return success_response(data=auth_service.list_sessions(user.id))


@router.delete("/auth/sessions/{session_id}", tags=["auth"], responses={200: {"model": ApiEnvelope[AuthSessionRow]}})
def revoke_session_api(session_id: int, confirm: bool = False, user: CurrentUser = Depends(current_user)):
    try:
        auth_service.require_action_confirmation(
            actor_user_id=user.id,
            action="auth.session.revoke",
            confirmed=confirm,
            details={"session_id": session_id},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    row = auth_service.revoke_session(actor_user_id=user.id, session_id=session_id, target_user_id=user.id)
    if row is None:
        raise HTTPException(status_code=404, detail="session not found")
    return success_response(data=row, message="session revoked")


@router.post("/auth/tokens", tags=["auth"], responses={200: {"model": ApiEnvelope[ApiTokenRow]}})
def create_api_token_api(payload: ApiTokenCreateRequest, user: CurrentUser = Depends(current_user)):
    try:
        auth_service.require_action_confirmation(
            actor_user_id=user.id,
            action="auth.api_token.create",
            confirmed=payload.confirm,
            details={"scopes": payload.scopes or ["self:read"], "expires_in_days": payload.expires_in_days},
        )
        token = auth_service.create_api_token(
            user_id=user.id,
            name=payload.name,
            scopes=payload.scopes,
            expires_in_days=payload.expires_in_days,
        )
        return success_response(data=token, message="token created")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/auth/tokens", tags=["auth"], responses={200: {"model": ApiEnvelope[list[ApiTokenRow]]}})
def list_api_tokens_api(user: CurrentUser = Depends(current_user)):
    return success_response(data=auth_service.list_api_tokens(user.id))


@router.delete("/auth/tokens/{token_id}", tags=["auth"], responses={200: {"model": ApiEnvelope[ApiTokenRow]}})
def revoke_api_token_api(token_id: int, confirm: bool = False, user: CurrentUser = Depends(current_user)):
    try:
        auth_service.require_action_confirmation(
            actor_user_id=user.id,
            action="auth.api_token.revoke",
            confirmed=confirm,
            details={"token_id": token_id},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    row = auth_service.revoke_api_token(user_id=user.id, token_id=token_id)
    if row is None:
        raise HTTPException(status_code=404, detail="token not found")
    return success_response(data=row, message="token revoked")


@router.post("/auth/password-reset/consume", tags=["auth"], responses={200: {"model": ApiEnvelope[PasswordResetConsumeResult]}})
def consume_password_reset_api(payload: PasswordResetConsumeRequest, request: Request):
    try:
        result = auth_service.reset_password(
            reset_code=payload.reset_code,
            new_password=payload.new_password,
            ip_address=_client_ip(request),
            user_agent=_user_agent(request),
        )
        return success_response(data=result, message="password reset")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/admin/users", tags=["auth"], responses={200: {"model": ApiEnvelope[list[AuthUser]]}})
def admin_list_users_api(_: CurrentUser = Depends(admin_user)):
    return success_response(data=auth_service.list_users())


@router.put("/admin/users/{user_id}/status", tags=["auth"], responses={200: {"model": ApiEnvelope[AuthUser]}})
def admin_set_user_status_api(user_id: int, payload: UserStatusRequest, actor: CurrentUser = Depends(admin_user)):
    try:
        target = auth_service.get_public_user(user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="user not found")
        auth_service.require_action_confirmation(
            actor_user_id=actor.id,
            target_user_id=user_id,
            action="auth.user.status_update",
            confirmed=payload.confirm,
            confirm_text=payload.confirm_text,
            expected_text=target["username"],
            details={"status": payload.status, "expected_text_type": "username"},
        )
        row = auth_service.set_user_status(actor_user_id=actor.id, user_id=user_id, status=payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="user not found")
    return success_response(data=row, message="user status updated")


@router.post("/admin/invites", tags=["auth"], responses={200: {"model": ApiEnvelope[InviteRow]}})
def admin_create_invite_api(payload: InviteCreateRequest, actor: CurrentUser = Depends(admin_user)):
    try:
        row = auth_service.create_invite(
            actor_user_id=actor.id,
            label=payload.label,
            max_uses=payload.max_uses,
            expires_in_days=payload.expires_in_days,
        )
        return success_response(data=row, message="invite created")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/admin/invites", tags=["auth"], responses={200: {"model": ApiEnvelope[list[InviteRow]]}})
def admin_list_invites_api(_: CurrentUser = Depends(admin_user)):
    return success_response(data=auth_service.list_invites())


@router.delete("/admin/invites/{invite_id}", tags=["auth"], responses={200: {"model": ApiEnvelope[InviteRow]}})
def admin_revoke_invite_api(invite_id: int, actor: CurrentUser = Depends(admin_user)):
    row = auth_service.revoke_invite(invite_id=invite_id, actor_user_id=actor.id)
    if row is None:
        raise HTTPException(status_code=404, detail="invite not found")
    return success_response(data=row, message="invite revoked")


@router.post("/admin/password-resets", tags=["auth"], responses={200: {"model": ApiEnvelope[PasswordResetCodeRow]}})
def admin_create_password_reset_api(payload: PasswordResetCreateRequest, actor: CurrentUser = Depends(admin_user)):
    try:
        target = auth_service.get_public_user(payload.user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="user not found")
        auth_service.require_action_confirmation(
            actor_user_id=actor.id,
            target_user_id=payload.user_id,
            action="auth.password_reset.create",
            confirmed=payload.confirm,
            confirm_text=payload.confirm_text,
            expected_text=target["username"],
            details={"expires_in_minutes": payload.expires_in_minutes, "expected_text_type": "username"},
        )
        row = auth_service.create_password_reset_code(
            actor_user_id=actor.id,
            user_id=payload.user_id,
            expires_in_minutes=payload.expires_in_minutes,
        )
        return success_response(data=row, message="password reset code created")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/admin/audit-logs", tags=["auth"], responses={200: {"model": ApiEnvelope[list[AuditLogRow]]}})
def admin_audit_logs_api(
    limit: int = Query(default=100, ge=1, le=500),
    _: CurrentUser = Depends(admin_user),
):
    return success_response(data=auth_service.list_audit_logs(limit=limit))
