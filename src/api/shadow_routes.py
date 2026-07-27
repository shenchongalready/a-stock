from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from src.api.auth_dependencies import current_user
from src.config.settings import project_relative_path
from src.infrastructure.responses import success_response
from src.services.ops.auth_service import CurrentUser
from src.services.account.shadow_account_service import (
    enqueue_shadow_account_analysis,
    get_shadow_account,
)
from src.services.account.trade_journal_service import TRADE_JOURNAL_UPLOAD_ROOT
from src.utils.upload_limits import UploadTooLargeError, decode_base64_upload, ensure_upload_size


router = APIRouter(prefix="/shadow-account", tags=["shadow-account"])


class ShadowAccountAnalyzeRequest(BaseModel):
    import_batch_id: int | None = None
    file_path: str | None = None
    file_content_base64: str | None = None
    file_name: str | None = None
    account_id: int | None = None
    filter_expr: str | None = None
    validation: dict[str, Any] | None = None
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    idempotency_key: str | None = None
    dispatch: bool = True
    timeout_seconds: int = Field(default=1800, ge=60, le=86400)


@router.post("/analyze")
def analyze_shadow_account_api(
    payload: ShadowAccountAnalyzeRequest,
    user: CurrentUser = Depends(current_user),
):
    data = payload.model_dump()
    data["user_id"] = user.id
    try:
        if data.get("file_content_base64"):
            data["file_path"] = _save_upload(
                user_id=user.id,
                filename=str(data.get("file_name") or "shadow_account.csv"),
                content=decode_base64_upload(str(data.pop("file_content_base64"))),
            )
        result = enqueue_shadow_account_analysis(
            payload=data,
            created_by_user_id=user.id,
            account_id=data.get("account_id"),
            idempotency_key=f"user:{user.id}:{payload.idempotency_key}" if payload.idempotency_key else None,
            dispatch=payload.dispatch,
        )
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(data=result, message="shadow account analysis queued" if result.get("dispatch") else "shadow account task exists")


@router.get("/{shadow_account_id}")
def get_shadow_account_api(
    shadow_account_id: int,
    user: CurrentUser = Depends(current_user),
):
    result = get_shadow_account(shadow_account_id, user_id=user.id)
    if result is None:
        raise HTTPException(status_code=404, detail="shadow account not found")
    return success_response(data=result)


def _save_upload(*, user_id: int, filename: str, content: bytes) -> str:
    ensure_upload_size(len(content))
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
