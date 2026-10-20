from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from src.api.auth_dependencies import current_user
from src.api.response_models import ApiEnvelope, TaskRunEnqueueResponse
from src.config.settings import project_relative_path
from src.infrastructure.postgres import fetch_val
from src.infrastructure.responses import success_response
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.infrastructure.upload_body_limit import _RequestBodyTooLarge
from src.services.ops.auth_service import CurrentUser
from src.services.account.trade_journal_service import TRADE_JOURNAL_UPLOAD_ROOT, enqueue_trade_journal_analysis
from src.services.data_sync.task_run_service import project_public_task_run
from src.services.public_error_service import (
    TRADE_JOURNAL_DISPATCH,
    TRADE_JOURNAL_NOT_FOUND,
    capture_public_exception,
    project_trade_journal_value_error,
)
from src.utils.upload_limits import (
    StreamedUpload,
    UploadTooLargeError,
    decode_base64_upload,
    ensure_upload_size,
    save_upload_file_stream,
    upload_max_bytes,
)
from src.utils.multipart_upload import parse_multipart_upload


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/trade-journal", tags=["trade-journal"])
_MULTIPART_FIELDS = frozenset(
    {
        "file",
        "account_id",
        "persist_reviews",
        "source_type",
        "analysis_type",
        "filter_expr",
        "idempotency_key",
        "dispatch",
        "timeout_seconds",
    }
)


class _RequestPayload(dict[str, Any]):
    upload_artifact: StreamedUpload | None = None


@router.post("/analyze", responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
async def analyze_trade_journal_api(request: Request, user: CurrentUser = Depends(current_user)):
    upload_artifact: StreamedUpload | None = None
    ownership_transferred = False
    try:
        payload = await _request_payload(request, user)
        upload_artifact = getattr(payload, "upload_artifact", None)
        result = await run_in_threadpool(
            enqueue_trade_journal_analysis,
            payload=payload,
            created_by_user_id=user.id,
            account_id=payload.get("account_id"),
            idempotency_key=f"user:{user.id}:{payload['idempotency_key']}" if payload.get("idempotency_key") else None,
            dispatch=bool(payload.get("dispatch", True)),
        )
        ownership_transferred = True
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=TRADE_JOURNAL_NOT_FOUND) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=project_trade_journal_value_error(exc)) from exc
    except TaskConcurrencyConflict:
        raise
    except HTTPException:
        raise
    except _RequestBodyTooLarge:
        # Let the outer ASGI guard emit the route-consistent 413 response.
        raise
    except Exception as exc:  # noqa: BLE001
        detail = capture_public_exception(
            logger,
            exc,
            category=TRADE_JOURNAL_DISPATCH,
            context="trade_journal.analyze",
        )
        raise HTTPException(status_code=503, detail=detail) from exc
    finally:
        if upload_artifact is not None:
            await _run_upload_finalizer_cancel_safe(
                upload_artifact,
                user_id=user.id,
                ownership_transferred=ownership_transferred,
            )
    public_result = dict(result)
    if isinstance(result.get("task"), dict):
        public_result["task"] = project_public_task_run(result["task"])
    return success_response(
        data=public_result,
        message="trade journal analysis queued" if result.get("dispatch") else "trade journal task exists",
    )


async def _request_payload(request: Request, user: CurrentUser) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "").lower()
    if content_type.startswith("multipart/form-data"):
        return await _multipart_request_payload(request, user)
    if content_type.startswith("application/x-www-form-urlencoded"):
        raise ValueError(
            "multipart/form-data is not supported; "
            "use application/json with file_content_base64 or a sandboxed file_path"
        )
    raw = await request.body()
    payload = json.loads(raw.decode("utf-8")) if raw else {}
    if not isinstance(payload, dict):
        raise ValueError("request body must be an object")
    payload["user_id"] = user.id
    content = None
    if payload.get("file_content_base64"):
        content = decode_base64_upload(str(payload.pop("file_content_base64")))
    if bool(payload.get("persist_reviews", True)) and payload.get("account_id") is None:
        raise HTTPException(status_code=422, detail="account_id is required when persist_reviews is true")
    if content is not None:
        payload["file_path"] = await run_in_threadpool(
            _save_upload,
            user_id=user.id,
            filename=str(payload.get("file_name") or "trade_journal.csv"),
            content=content,
        )
    return payload


async def _multipart_request_payload(request: Request, user: CurrentUser) -> _RequestPayload:
    parsed = await parse_multipart_upload(request, file_limit=upload_max_bytes())
    artifact: StreamedUpload | None = None
    try:
        values: dict[str, Any] = {}
        for key, value in parsed.items:
            if key not in _MULTIPART_FIELDS or key in values:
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
        payload = _multipart_form_fields(values)
        payload["user_id"] = user.id
        if bool(payload.get("persist_reviews", True)) and payload.get("account_id") is None:
            raise HTTPException(
                status_code=422,
                detail="account_id is required when persist_reviews is true",
            )
        artifact = await save_upload_file_stream(
            upload,
            target_dir=TRADE_JOURNAL_UPLOAD_ROOT / str(user.id),
            limit=upload_max_bytes(),
        )
        payload["file_path"] = project_relative_path(artifact.path)
        payload.upload_artifact = artifact
        return payload
    finally:
        try:
            await _close_multipart_cancel_safe(parsed)
        except BaseException:
            if artifact is not None:
                await _run_upload_finalizer_cancel_safe(
                    artifact,
                    user_id=user.id,
                    ownership_transferred=False,
                )
            raise


def _multipart_form_fields(values: dict[str, Any]) -> _RequestPayload:
    payload = _RequestPayload()
    account_id = _optional_form_int(values.get("account_id"), field="account_id", minimum=1)
    if account_id is not None:
        payload["account_id"] = account_id
    payload["persist_reviews"] = _optional_form_bool(
        values.get("persist_reviews"),
        field="persist_reviews",
        default=True,
    )
    payload["dispatch"] = _optional_form_bool(
        values.get("dispatch"),
        field="dispatch",
        default=True,
    )
    timeout = _optional_form_int(
        values.get("timeout_seconds"),
        field="timeout_seconds",
        minimum=60,
        maximum=86400,
    )
    if timeout is not None:
        payload["timeout_seconds"] = timeout
    for field in ("source_type", "analysis_type", "filter_expr", "idempotency_key"):
        if field in values:
            payload[field] = str(values[field])
    return payload


def _optional_form_bool(value: Any, *, field: str, default: bool) -> bool:
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    raise ValueError(f"invalid multipart form field: {field}")


def _optional_form_int(
    value: Any,
    *,
    field: str,
    minimum: int,
    maximum: int | None = None,
) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        parsed = int(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"invalid multipart form field: {field}") from exc
    if parsed < minimum or (maximum is not None and parsed > maximum):
        raise ValueError(f"invalid multipart form field: {field}")
    return parsed


async def _close_multipart_cancel_safe(parsed: Any) -> None:
    task = asyncio.create_task(parsed.close())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        except asyncio.CancelledError:
            pass
        raise


async def _run_upload_finalizer_cancel_safe(
    upload: StreamedUpload,
    *,
    user_id: int,
    ownership_transferred: bool,
) -> None:
    task = asyncio.create_task(
        run_in_threadpool(
            _finalize_upload_claim,
            upload,
            user_id=user_id,
            ownership_transferred=ownership_transferred,
        )
    )
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def _cleanup_unowned_upload(upload: StreamedUpload, *, user_id: int) -> None:
    _finalize_upload_claim(
        upload,
        user_id=user_id,
        ownership_transferred=False,
    )


def _finalize_upload_claim(
    upload: StreamedUpload,
    *,
    user_id: int,
    ownership_transferred: bool,
) -> None:
    try:
        if (
            upload.created
            and not ownership_transferred
            and not _task_run_references_upload(upload.path, user_id=user_id)
        ):
            upload.path.unlink(missing_ok=True)
    finally:
        upload.claim.release()


def _task_run_references_upload(path: Path, *, user_id: int) -> bool:
    absolute = str(path.resolve())
    relative = project_relative_path(path)
    try:
        return bool(
            fetch_val(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM task_runs
                    WHERE task_type = 'trade_journal.analyze'
                      AND created_by_user_id = :user_id
                      AND payload->>'file_path' IN (:absolute_path, :relative_path)
                )
                """,
                {
                    "user_id": int(user_id),
                    "absolute_path": absolute,
                    "relative_path": relative,
                },
            )
        )
    except Exception:  # noqa: BLE001 - fail safe: never delete a possibly owned upload
        logger.warning("trade journal upload ownership lookup failed", exc_info=True)
        return True


def _save_upload(*, user_id: int, filename: str, content: bytes) -> str:
    ensure_upload_size(len(content), limit=upload_max_bytes())
    suffix = Path(filename).suffix.lower() or ".csv"
    if suffix not in {".csv", ".xlsx", ".xls"}:
        raise ValueError("unsupported file extension: expected .csv/.xlsx/.xls")
    if not content:
        raise ValueError("uploaded file is empty")
    digest = hashlib.sha256(content).hexdigest()[:16]
    target_dir = TRADE_JOURNAL_UPLOAD_ROOT / str(user_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{digest}{suffix}"
    target.write_bytes(content)
    return project_relative_path(target)
