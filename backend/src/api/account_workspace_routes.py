from __future__ import annotations

import asyncio
import json
from datetime import date, time
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from src.api.auth_dependencies import current_user
from src.api.response_models import (
    AccountImportBatchRow,
    AccountImportConfirmResult,
    AccountImportPreviewResult,
    AccountImportRevertResult,
    AccountImportRow,
    AccountNewsResult,
    AccountOverview,
    AccountPosition,
    AccountRecalcResult,
    AccountReview,
    AccountReviewPage,
    AccountTrade,
    AccountTradeRevertResult,
    ApiEnvelope,
    CashFlowRow,
    InvestmentAccount,
    InvestmentAccountValuedRow,
    PortfolioRiskExposure,
    PositionSuggestionResponse,
)
from src.config.settings import project_relative_path
from src.infrastructure.responses import success_response
from src.services.account.accounting import AccountLedgerValidationError
from src.services.account import account_workspace_service as service
from src.services.account import account_trade_import_service as import_service
from src.services.news_service import list_holding_related_news
from src.services.portfolio.portfolio_risk_service import analyze_portfolio_risk_exposure
from src.services.portfolio.position_sizing_service import generate_position_suggestions
from src.services.ops.auth_service import CurrentUser
from src.utils.multipart_upload import close_multipart_upload, parse_multipart_upload
from src.utils.upload_limits import (
    StreamedUpload,
    UploadTooLargeError,
    finalize_streamed_upload,
    save_upload_file_stream,
    upload_max_bytes,
)

router = APIRouter(prefix="/investment-accounts", tags=["accounts"])
_IMPORT_MULTIPART_FIELDS = frozenset({"file", "broker_template", "column_mapping"})
_IMPORT_JSON_FIELDS = frozenset({"file_path", "broker_template", "column_mapping"})

class AccountCreate(BaseModel):
    broker_name: str = Field(default="未设置券商", min_length=1, max_length=160)
    account_name: str = Field(min_length=1, max_length=160)
    account_no_masked: str | None = Field(default=None, max_length=120)
    account_type: str = Field(default="SECURITIES", max_length=40)
    currency: str = Field(default="CNY", max_length=16)
    metadata: dict[str, Any] = Field(default_factory=dict)

class AccountUpdate(BaseModel):
    broker_name: str | None = Field(default=None, max_length=160)
    account_name: str | None = Field(default=None, max_length=160)
    account_no_masked: str | None = Field(default=None, max_length=120)
    account_type: str | None = Field(default=None, max_length=40)
    currency: str | None = Field(default=None, max_length=16)
    status: str | None = Field(default=None, pattern="^(ACTIVE|ARCHIVED)$")

class TradeCreate(BaseModel):
    ts_code: str = Field(min_length=5, max_length=24)
    stock_name: str | None = Field(default=None, max_length=160)
    trade_date: date
    trade_time: time | None = None
    side: str = Field(pattern="^(BUY|SELL|buy|sell)$")
    price: Decimal = Field(gt=0)
    quantity: Decimal = Field(gt=0)
    amount: Decimal | None = Field(default=None, ge=0)
    fee: Decimal = Field(default=Decimal("0"), ge=0)
    tax: Decimal = Field(default=Decimal("0"), ge=0)
    external_id: str | None = Field(default=None, max_length=160)
    reason: str | None = None
    plan: str | None = None
    market_context: str | None = None
    emotion_score: int | None = Field(default=None, ge=0, le=10)
    confidence_score: int | None = Field(default=None, ge=0, le=10)
    source: str = Field(default="MANUAL", max_length=40)


class TradeRevertRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _trim_reason(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("reason must not be blank")
        return normalized

class CashFlowCreate(BaseModel):
    flow_type: str = Field(min_length=2, max_length=40)
    flow_date: date
    amount: Decimal
    currency: str = Field(default="CNY", max_length=16)
    ts_code: str | None = Field(default=None, max_length=24)
    note: str | None = None
    source: str = Field(default="MANUAL", max_length=40)


def _not_found(exc: LookupError) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))

@router.get("", responses={200: {"model": ApiEnvelope[list[InvestmentAccountValuedRow]]}})
def accounts_api(user: CurrentUser = Depends(current_user)):
    return success_response(service.list_accounts_with_valuation(user.id))

@router.post("", responses={200: {"model": ApiEnvelope[InvestmentAccount]}})
def create_account_api(payload: AccountCreate, user: CurrentUser = Depends(current_user)):
    data = payload.model_dump()
    data["metadata"] = json.dumps(data["metadata"], ensure_ascii=False)
    return success_response(service.create_account(user.id, data), "investment account created")

@router.put("/{account_id}")
def update_account_api(account_id: int, payload: AccountUpdate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.update_account(user.id, account_id, payload.model_dump(exclude_unset=True)),
            "investment account updated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/overview", responses={200: {"model": ApiEnvelope[AccountOverview]}})
def overview_api(
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(service.account_overview(user.id, account_id, realtime=realtime))
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/positions", responses={200: {"model": ApiEnvelope[list[AccountPosition]]}})
def positions_api(
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(service.list_positions(user.id, account_id, realtime=realtime))
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/trades", responses={200: {"model": ApiEnvelope[list[AccountTrade]]}})
def trades_api(
    account_id: int | None = Query(default=None),
    include_reverted: bool = Query(default=False),
    user: CurrentUser = Depends(current_user),
):
    try:
        rows = (
            service.list_trades(user.id, account_id, include_reverted=True)
            if include_reverted
            else service.list_trades(user.id, account_id)
        )
        return success_response(rows)
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/{account_id}/trades", responses={200: {"model": ApiEnvelope[AccountTrade]}})
def create_trade_api(account_id: int, payload: TradeCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.create_trade(user.id, account_id, payload.model_dump()),
            "trade created and positions recalculated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except AccountLedgerValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/{account_id}/trades/{trade_id}/revert",
    responses={200: {"model": ApiEnvelope[AccountTradeRevertResult]}},
)
def revert_manual_trade_api(
    account_id: int,
    trade_id: int,
    payload: TradeRevertRequest,
    user: CurrentUser = Depends(current_user),
):
    try:
        return success_response(
            service.revert_manual_trade(
                user.id,
                account_id,
                trade_id,
                reason=payload.reason,
            ),
            "trade reverted and positions recalculated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except service.ImportedTradeRequiresBatchRevert as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "IMPORTED_TRADE_REQUIRES_BATCH_REVERT",
                "message": "Imported trades must be reverted through their import batch.",
            },
        ) from exc
    except service.ManualTradeRevertNotAllowed as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "MANUAL_TRADE_REVERT_NOT_ALLOWED",
                "message": "This trade cannot be reverted through the manual trade endpoint.",
            },
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/{account_id}/imports",
    responses={200: {"model": ApiEnvelope[AccountImportPreviewResult]}},
)
async def create_account_import_api(
    account_id: int,
    request: Request,
    user: CurrentUser = Depends(current_user),
):
    artifact: StreamedUpload | None = None
    keep_file = False
    try:
        # Reject cross-tenant account ids before consuming multipart/JSON bytes,
        # publishing an artifact, hashing, or invoking any parser. The import
        # service repeats this gate with FOR UPDATE inside its transaction.
        await run_in_threadpool(service.assert_account_owned, user.id, account_id)
        payload, artifact = await _account_import_payload(request, user_id=user.id)
        preview_task = asyncio.create_task(
            run_in_threadpool(
                import_service.create_account_import_preview,
                user_id=user.id,
                account_id=account_id,
                **payload,
            )
        )
        try:
            result = await asyncio.shield(preview_task)
        except asyncio.CancelledError:
            # A worker thread cannot be safely killed mid-transaction. Resolve
            # its ownership outcome before releasing the content-addressed
            # claim, then preserve a file only if preview committed.
            try:
                await preview_task
            except BaseException:
                pass
            else:
                keep_file = True
            raise
        keep_file = True
        return success_response(
            import_service.project_account_import_result(result),
            "account import preview created",
        )
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except LookupError as exc:
        raise _not_found(exc) from exc
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if artifact is not None:
            await finalize_streamed_upload(artifact, keep_file=keep_file)


@router.get(
    "/imports",
    responses={200: {"model": ApiEnvelope[list[AccountImportBatchRow]]}},
)
def account_imports_api(
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    try:
        rows = import_service.list_account_import_batches(user.id, account_id)
        return success_response(
            [import_service.project_account_import_batch(row) for row in rows]
        )
    except LookupError as exc:
        raise _not_found(exc) from exc


@router.get(
    "/imports/{batch_id}/rows",
    responses={200: {"model": ApiEnvelope[list[AccountImportRow]]}},
)
def account_import_rows_api(
    batch_id: int,
    user: CurrentUser = Depends(current_user),
):
    try:
        rows = import_service.list_account_import_rows(user.id, batch_id)
        return success_response(
            [import_service.project_account_import_row(row) for row in rows]
        )
    except LookupError as exc:
        raise _not_found(exc) from exc


@router.post(
    "/imports/{batch_id}/confirm",
    responses={200: {"model": ApiEnvelope[AccountImportConfirmResult]}},
)
def confirm_account_import_api(
    batch_id: int,
    user: CurrentUser = Depends(current_user),
):
    try:
        result = import_service.confirm_account_import_batch(user.id, batch_id)
        return success_response(
            import_service.project_account_import_result(result),
            "account import confirmed",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/imports/{batch_id}/revert",
    responses={200: {"model": ApiEnvelope[AccountImportRevertResult]}},
)
def revert_account_import_api(
    batch_id: int,
    user: CurrentUser = Depends(current_user),
):
    try:
        result = import_service.revert_account_import_batch(user.id, batch_id)
        return success_response(
            import_service.project_account_import_result(result),
            "account import reverted",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


async def _account_import_payload(
    request: Request,
    *,
    user_id: int,
) -> tuple[dict[str, Any], StreamedUpload | None]:
    content_type = str(request.headers.get("content-type") or "").lower()
    if content_type.startswith("multipart/form-data"):
        return await _account_import_multipart_payload(request, user_id=user_id)
    if not content_type.startswith("application/json"):
        raise ValueError("content type must be application/json or multipart/form-data")
    raw = await request.json()
    if not isinstance(raw, dict) or set(raw) - _IMPORT_JSON_FIELDS:
        raise ValueError("invalid account import request")
    file_path = raw.get("file_path")
    if not isinstance(file_path, str) or not file_path.strip():
        raise ValueError("file_path is required")
    resolved = import_service.resolve_account_import_path(user_id, file_path)
    return {
        "file_path": str(resolved),
        "broker_template": _broker_template(raw.get("broker_template")),
        "column_mapping": _column_mapping(raw.get("column_mapping")),
    }, None


async def _account_import_multipart_payload(
    request: Request,
    *,
    user_id: int,
) -> tuple[dict[str, Any], StreamedUpload]:
    parsed = await parse_multipart_upload(request, file_limit=upload_max_bytes())
    artifact: StreamedUpload | None = None
    try:
        values: dict[str, Any] = {}
        for key, value in parsed.items:
            if key not in _IMPORT_MULTIPART_FIELDS or key in values:
                raise ValueError("invalid multipart form")
            if key == "file":
                if not isinstance(value, UploadFile):
                    raise ValueError("invalid multipart form")
            elif isinstance(value, UploadFile):
                raise ValueError("invalid multipart form")
            values[key] = value
        upload = values.pop("file", None)
        if not isinstance(upload, UploadFile):
            raise ValueError("file is required")
        artifact = await save_upload_file_stream(
            upload,
            target_dir=import_service.ACCOUNT_IMPORT_UPLOAD_ROOT / str(user_id),
            limit=upload_max_bytes(),
        )
        return {
            "file_path": project_relative_path(artifact.path),
            "broker_template": _broker_template(values.get("broker_template")),
            "column_mapping": _column_mapping(values.get("column_mapping")),
        }, artifact
    finally:
        try:
            await close_multipart_upload(parsed)
        except BaseException:
            if artifact is not None:
                await finalize_streamed_upload(artifact, keep_file=False)
            raise


def _broker_template(value: Any) -> str:
    template = str(value or "STANDARD").strip().upper()
    if template not in import_service.SUPPORTED_TEMPLATES:
        raise ValueError("unsupported broker_template")
    return template


def _column_mapping(value: Any) -> dict[str, str] | None:
    if value in (None, ""):
        return None
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("invalid column_mapping") from exc
    if not isinstance(value, dict) or any(
        not isinstance(key, str) or not isinstance(item, str)
        for key, item in value.items()
    ):
        raise ValueError("invalid column_mapping")
    return dict(value)


@router.get("/cash-flows", responses={200: {"model": ApiEnvelope[list[CashFlowRow]]}})
def cash_flows_api(account_id: int | None = Query(default=None), user: CurrentUser = Depends(current_user)):
    try:
        return success_response(service.list_cash_flows(user.id, account_id))
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/{account_id}/cash-flows", responses={200: {"model": ApiEnvelope[CashFlowRow]}})
def create_cash_flow_api(account_id: int, payload: CashFlowCreate, user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.create_cash_flow(user.id, account_id, payload.model_dump()),
            "cash flow created",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get(
    "/reviews",
    responses={200: {"model": ApiEnvelope[list[AccountReview] | AccountReviewPage]}},
)
def reviews_api(
    account_id: int | None = Query(default=None),
    paginated: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    try:
        if paginated:
            return success_response(
                service.list_reviews_page(user.id, account_id, limit=limit, cursor=cursor)
            )
        return success_response(service.list_reviews(user.id, account_id))
    except LookupError as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get("/risk", responses={200: {"model": ApiEnvelope[PortfolioRiskExposure]}})
def risk_api(
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    try:
        overview = service.account_analysis_overview(user.id, account_id, realtime=realtime)
        return success_response(
            analyze_portfolio_risk_exposure(realtime=realtime, overview=overview)
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/position-suggestions", responses={200: {"model": ApiEnvelope[PositionSuggestionResponse]}})
def position_suggestions_api(
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    try:
        overview = service.account_analysis_overview(user.id, account_id, realtime=realtime)
        exposure = analyze_portfolio_risk_exposure(realtime=realtime, overview=overview)
        return success_response(
            generate_position_suggestions(realtime=realtime, exposure=exposure)
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.get("/news", responses={200: {"model": ApiEnvelope[AccountNewsResult]}})
def holding_news_api(
    account_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: CurrentUser = Depends(current_user),
):
    try:
        positions = service.list_positions(user.id, account_id, realtime=False)
        return success_response(
            list_holding_related_news(
                ts_codes=sorted({str(row["ts_code"]) for row in positions}),
                account_id=account_id,
                limit=limit,
            )
        )
    except LookupError as exc:
        raise _not_found(exc) from exc

@router.post("/recalculate", responses={200: {"model": ApiEnvelope[AccountRecalcResult]}})
def recalculate_api(account_id: int | None = Query(default=None), user: CurrentUser = Depends(current_user)):
    try:
        return success_response(
            service.recalculate_positions(user.id, account_id),
            "positions recalculated",
        )
    except LookupError as exc:
        raise _not_found(exc) from exc
