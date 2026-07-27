from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth_dependencies import current_user
from src.api.response_models import AUDIT_COVERAGE_NOTE, ApiEnvelope, LLMCall, LLMChatResponse
from src.domain.schemas import LLMChatRequest
from src.infrastructure.llm_client import LLMClientError
from src.infrastructure.responses import success_response
from src.services.ops.auth_service import CurrentUser
from src.services.llm.llm_service import chat as llm_chat
from src.services.llm.llm_service import list_llm_calls


router = APIRouter()


@router.post("/llm/chat", tags=["llm"], responses={200: {"model": ApiEnvelope[LLMChatResponse]}})
def llm_chat_api(payload: LLMChatRequest, user: CurrentUser = Depends(current_user)):
    try:
        payload.user_id = user.id
        payload.family_id = None
        return success_response(data=llm_chat(payload), message="llm chat ok")
    except LLMClientError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/llm/calls", tags=["llm"], responses={200: {"model": ApiEnvelope[list[LLMCall]]}})
def list_llm_calls_api(
    limit: int = Query(default=50, ge=1, le=200),
    task_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    response = success_response(data=list_llm_calls(limit=limit, task_type=task_type, status=status, user=user))
    # 观测性维:片面覆盖诚实标——envelope 顶层 meta(additive·data 仍为 list 不破形)
    response["meta"] = {"coverage_note": AUDIT_COVERAGE_NOTE}
    return response
