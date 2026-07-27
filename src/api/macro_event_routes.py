from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from src.api.response_models import ApiEnvelope, MacroEventProbabilitiesResponse
from src.infrastructure.responses import success_response
from src.services.event.macro_event_probability_service import list_event_probabilities


router = APIRouter(tags=["macro"])


@router.get("/macro/event-probabilities", responses={200: {"model": ApiEnvelope[MacroEventProbabilitiesResponse]}})
def list_macro_event_probabilities_api(
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    try:
        return success_response(data=list_event_probabilities(category=category, limit=limit))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
