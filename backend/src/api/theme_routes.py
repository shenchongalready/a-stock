from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src.api.auth_dependencies import admin_user, current_user
from src.api.response_models import (
    ApiEnvelope,
    RemovedResult,
    Theme,
    ThemeAutoCandidatePage,
    ThemeMember,
    WatchlistGroup,
)
from src.infrastructure.responses import success_response
from src.services.account.account_workspace_service import assert_account_owned
from src.services.ops import theme_auto_candidate_service as auto_candidate_service
from src.services.ops import theme_service as service
from src.services.ops.auth_service import CurrentUser


router = APIRouter(tags=["themes"])


class ThemeCreate(BaseModel):
    slug: str | None = Field(default=None, max_length=120)
    name: str = Field(min_length=1, max_length=160)
    name_en: str | None = Field(default=None, max_length=160)
    category: str | None = Field(default=None, max_length=80)
    parent_id: int | None = None
    kind: str = Field(default="USER", max_length=20)
    description: str | None = None
    sort_order: int = Field(default=100, ge=0)
    status: str = Field(default="ACTIVE", max_length=20)


class ThemeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    name_en: str | None = Field(default=None, max_length=160)
    category: str | None = Field(default=None, max_length=80)
    parent_id: int | None = None
    description: str | None = None
    sort_order: int | None = Field(default=None, ge=0)
    status: str | None = Field(default=None, max_length=20)


class ThemeMemberCreate(BaseModel):
    ts_code: str = Field(min_length=1, max_length=24)
    stock_name: str | None = Field(default=None, max_length=160)
    weight: Decimal | None = None
    source: str = Field(default="MANUAL", max_length=80)
    note: str | None = None


class WatchlistGroupCreate(BaseModel):
    account_id: int | None = None
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    kind: str = Field(default="CUSTOM", max_length=40)
    theme_id: int | None = None
    sort_order: int = Field(default=100, ge=0)
    status: str = Field(default="ACTIVE", max_length=20)


class WatchlistGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    kind: str | None = Field(default=None, max_length=40)
    theme_id: int | None = None
    sort_order: int | None = Field(default=None, ge=0)
    status: str | None = Field(default=None, max_length=20)


class ThemeAdoptRequest(BaseModel):
    # C-4 子二:收养时可选覆盖(不给则保留 LLM 提议值)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    category: str | None = Field(default=None, max_length=80)


def _bad_request(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _not_found(exc: LookupError) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


def _assert_account(user_id: int, account_id: int | None) -> None:
    if account_id is None:
        return
    assert_account_owned(user_id, account_id)


@router.get("/themes", responses={200: {"model": ApiEnvelope[list[Theme]]}})
def list_themes_api(
    include_system: bool = Query(default=True),
    status: str = Query(default="ACTIVE"),
    parent_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.list_themes(
                user.id,
                include_system=include_system,
                status=status,
                parent_id=parent_id,
            )
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/themes", responses={200: {"model": ApiEnvelope[Theme]}})
def create_theme_api(payload: ThemeCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.create_theme(user.id, payload.model_dump()), "theme created")
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/themes/{theme_id}")
def get_theme_api(theme_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.get_theme(user.id, theme_id))
    except LookupError as exc:
        raise _not_found(exc) from exc


@router.patch("/themes/{theme_id}", responses={200: {"model": ApiEnvelope[Theme]}})
def update_theme_api(theme_id: int, payload: ThemeUpdate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.update_theme(user.id, theme_id, payload.model_dump(exclude_unset=True)),
            "theme updated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.delete("/themes/{theme_id}", responses={200: {"model": ApiEnvelope[Theme]}})
def delete_theme_api(theme_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.delete_theme(user.id, theme_id), "theme deleted")
    except LookupError as exc:
        raise _not_found(exc) from exc


@router.get(
    "/admin/themes/auto-candidates",
    responses={200: {"model": ApiEnvelope[ThemeAutoCandidatePage]}},
)
def admin_list_auto_theme_candidates_api(
    status: str = Query(default="ACTIVE"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _: CurrentUser = Depends(admin_user),
):
    try:
        return success_response(
            auto_candidate_service.list_auto_theme_candidates(
                status=status,
                limit=limit,
                offset=offset,
            )
        )
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/admin/themes/{theme_id}/adopt", responses={200: {"model": ApiEnvelope[Theme]}})
def admin_adopt_theme_api(
    theme_id: int,
    payload: ThemeAdoptRequest | None = None,
    _: CurrentUser = Depends(admin_user),  # C-4 子二·收养闸(F-001 越权面已入册·非 admin 403)
):
    body = payload or ThemeAdoptRequest()
    try:
        return success_response(
            service.adopt_auto_theme(theme_id, name=body.name, category=body.category),
            "theme adopted",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/admin/themes/{theme_id}/reject", responses={200: {"model": ApiEnvelope[Theme]}})
def admin_reject_theme_api(
    theme_id: int,
    _: CurrentUser = Depends(admin_user),  # C-4 子二·收养闸(F-001 越权面已入册·非 admin 403)
):
    try:
        return success_response(service.reject_auto_theme(theme_id), "theme rejected")
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/themes/{theme_id}/members", responses={200: {"model": ApiEnvelope[list[ThemeMember]]}})
def list_theme_members_api(theme_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.list_theme_members(user.id, theme_id))
    except LookupError as exc:
        raise _not_found(exc) from exc


@router.post("/themes/{theme_id}/members", responses={200: {"model": ApiEnvelope[ThemeMember]}})
def add_theme_member_api(theme_id: int, payload: ThemeMemberCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.add_theme_member(user.id, theme_id, payload.model_dump()), "theme member saved")
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.delete("/themes/{theme_id}/members/{ts_code}", responses={200: {"model": ApiEnvelope[RemovedResult]}})
def remove_theme_member_api(theme_id: int, ts_code: str, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.remove_theme_member(user.id, theme_id, ts_code), "theme member removed")
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/watchlist-groups", tags=["watchlist"], responses={200: {"model": ApiEnvelope[list[WatchlistGroup]]}})
def list_watchlist_groups_api(
    account_id: int | None = Query(default=None),
    status: str = Query(default="ACTIVE"),
    user: CurrentUser = Depends(current_user),
):
    try:
        _assert_account(user.id, account_id)
        return success_response(service.list_watchlist_groups(user.id, account_id=account_id, status=status))
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.post("/watchlist-groups", tags=["watchlist"], responses={200: {"model": ApiEnvelope[WatchlistGroup]}})
def create_watchlist_group_api(payload: WatchlistGroupCreate, user: CurrentUser = Depends(current_user)):
    try:
        _assert_account(user.id, payload.account_id)
        return success_response(service.create_watchlist_group(user.id, payload.model_dump()), "watchlist group created")
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.get("/watchlist-groups/{group_id}", tags=["watchlist"])
def get_watchlist_group_api(group_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.get_watchlist_group(user.id, group_id))
    except LookupError as exc:
        raise _not_found(exc) from exc


@router.patch("/watchlist-groups/{group_id}", tags=["watchlist"], responses={200: {"model": ApiEnvelope[WatchlistGroup]}})
def update_watchlist_group_api(group_id: int, payload: WatchlistGroupUpdate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.update_watchlist_group(user.id, group_id, payload.model_dump(exclude_unset=True)),
            "watchlist group updated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise _bad_request(exc) from exc


@router.delete("/watchlist-groups/{group_id}", tags=["watchlist"], responses={200: {"model": ApiEnvelope[WatchlistGroup]}})
def delete_watchlist_group_api(group_id: int, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.delete_watchlist_group(user.id, group_id), "watchlist group deleted")
    except LookupError as exc:
        raise _not_found(exc) from exc
