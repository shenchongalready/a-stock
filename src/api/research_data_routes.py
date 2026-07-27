import logging

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
)

from src.api.auth_dependencies import admin_user, current_user
from src.api.response_models import (
    AnnouncementInsightRow,
    ApiEnvelope,
    CapitalLayerSnapshot,
    ConceptAttributionResponse,
    EpsForecastResponse,
    ResearchDownloadResult,
    ResearchItem,
    ResearchSignalsResponse,
    TaskRunEnqueueResponse,
)
from src.domain.schemas import (
    AnnouncementFullUpgradeRequest,
    AnnouncementInsightBackfillRequest,
    ResearchPdfAnalysisRequest,
)
from src.infrastructure.responses import success_response
from src.infrastructure.task_queue import enqueue_task_run
from src.services.data_sync.task_error_service import capture_task_exception
from src.services.ops.announcement_parser_service import (
    backfill_announcement_insights,
    list_public_announcement_insights,
    upgrade_high_value_announcement_full_insights,
)
from src.services.providers.baidu_concept_service import fetch_concept_attribution
from src.services.providers.eastmoney_capital_layer_service import fetch_capital_layer_snapshot
from src.services.providers.eastmoney_research_service import (
    analyze_research_pdf,
    download_research_pdf,
    fetch_research_list,
    fetch_research_signals,
    serialize_items as serialize_research_items,
)
from src.services.providers.ths_eps_forecast_service import fetch_eps_forecast
from src.services.data_sync.task_run_service import (
    create_task_run,
    get_task_run,
    mark_task_failed,
    project_public_task_run,
    task_run_should_dispatch,
)
from src.services.ops.auth_service import CurrentUser

logger = logging.getLogger(__name__)
router = APIRouter()

@router.get("/research/list", tags=["research"], responses={200: {"model": ApiEnvelope[list[ResearchItem]]}})
def research_list_api(
    ts_code: str | None = Query(default=None, description="如 600000.SH；留空 = 全市场"),
    industry: str = Query(default="*"),
    days: int = Query(default=180, ge=7, le=720),
    page_size: int = Query(default=30, ge=1, le=100),
    page_no: int = Query(default=1, ge=1, le=50),
):
    try:
        items = fetch_research_list(
            ts_code=ts_code,
            industry=industry,
            days=days,
            page_size=page_size,
            page_no=page_no,
        )
        return success_response(data=serialize_research_items(items))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

@router.post("/research/download/{info_code}", tags=["research"], responses={200: {"model": ApiEnvelope[ResearchDownloadResult]}})
def research_download_pdf_api(info_code: str):
    try:
        path = download_research_pdf(info_code)
        return success_response(
            data={"path": path, "info_code": info_code},
            message="research downloaded",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

@router.get("/research/insights/{info_code}", tags=["research"])
def research_pdf_insights_api(
    info_code: str,
    max_pages: int = Query(default=12, ge=1, le=40),
    max_chars: int = Query(default=30000, ge=1000, le=120000),
):
    try:
        return success_response(
            data=analyze_research_pdf(
                info_code,
                max_pages=max_pages,
                max_chars=max_chars,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

@router.post("/research/insights/{info_code}/async", tags=["research"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def research_pdf_insights_async_api(
    info_code: str,
    payload: ResearchPdfAnalysisRequest,
    user: CurrentUser = Depends(current_user),
):
    normalized_info_code = info_code.strip()
    if not normalized_info_code:
        raise HTTPException(status_code=400, detail="info_code is empty")

    task = create_task_run(
        task_type="research.pdf_analysis",
        payload={
            "info_code": normalized_info_code,
            "max_pages": payload.max_pages,
            "max_chars": payload.max_chars,
        },
        idempotency_key=(
            f"user:{user.id}:research.pdf_analysis:{payload.idempotency_key}"
            if payload.idempotency_key
            else None
        ),
        created_by_user_id=user.id,
        max_retries=1,
        retry_delay_seconds=60,
    )
    dispatch = None
    if task_run_should_dispatch(task):
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            public_error = capture_task_exception(
                logger,
                exc,
                task_id=int(task["id"]),
                task_type="research.pdf_analysis",
                phase="dispatch",
                error_code="RESEARCH_PDF_DISPATCH_FAILED",
            )
            mark_task_failed(
                int(task["id"]),
                error_code="DISPATCH_FAILED",
                error_summary=public_error,
            )
            raise HTTPException(status_code=503, detail=public_error) from exc
    public_task = project_public_task_run(get_task_run(int(task["id"])) or task)
    return success_response(
        data={"task": public_task, "dispatch": dispatch},
        message="research PDF analysis queued" if dispatch else "research PDF analysis task exists",
    )

@router.get("/research/stocks/{ts_code}/signals", tags=["research"], responses={200: {"model": ApiEnvelope[ResearchSignalsResponse]}})
def research_stock_signals_api(
    ts_code: str,
    days: int = Query(default=365, ge=30, le=1080),
    page_size: int = Query(default=50, ge=1, le=100),
):
    try:
        return success_response(
            data=fetch_research_signals(
                ts_code=ts_code,
                days=days,
                page_size=page_size,
            )
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

@router.get("/capital/stocks/{ts_code}/snapshot", tags=["capital"], responses={200: {"model": ApiEnvelope[CapitalLayerSnapshot]}})
def capital_stock_snapshot_api(ts_code: str):
    try:
        return success_response(data=fetch_capital_layer_snapshot(ts_code))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

@router.get("/analytics/stocks/{ts_code}/eps-forecast", tags=["analytics"], responses={200: {"model": ApiEnvelope[EpsForecastResponse]}})
def analytics_eps_forecast_api(ts_code: str):
    try:
        return success_response(data=fetch_eps_forecast(ts_code))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

@router.get("/analytics/stocks/{ts_code}/concept-attribution", tags=["analytics"], responses={200: {"model": ApiEnvelope[ConceptAttributionResponse]}})
def analytics_concept_attribution_api(ts_code: str):
    try:
        return success_response(data=fetch_concept_attribution(ts_code))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)) from exc

@router.get("/analytics/stocks/{ts_code}/announcement-insights", tags=["analytics"], responses={200: {"model": ApiEnvelope[list[AnnouncementInsightRow]]}})
def analytics_announcement_insights_api(
    ts_code: str,
    limit: int = Query(default=20, ge=1, le=100),
):
    return success_response(data=list_public_announcement_insights(ts_code.upper(), limit=limit))

@router.post("/analytics/announcement-insights/backfill", tags=["analytics"])
def announcement_insights_backfill_api(
    ts_code: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    _: CurrentUser = Depends(admin_user),
):
    return success_response(
        data=backfill_announcement_insights(ts_code=ts_code, limit=limit),
        message="announcement insights parsed",
    )

@router.post("/analytics/announcement-insights/backfill/async", tags=["analytics"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def announcement_insights_backfill_async_api(
    payload: AnnouncementInsightBackfillRequest,
    _: CurrentUser = Depends(admin_user),
):
    task = create_task_run(
        task_type="announcement.insights_backfill",
        payload={
            "ts_code": payload.ts_code.upper() if payload.ts_code else None,
            "limit": payload.limit,
            "workers": payload.workers,
            "parse_mode": payload.parse_mode,
            "full_pdf_policy": payload.full_pdf_policy,
            "min_full_score": payload.min_full_score,
            "recent_days": payload.recent_days,
            "run_until_empty": payload.run_until_empty,
            "max_rounds": payload.max_rounds,
        },
        idempotency_key=payload.idempotency_key,
    )
    dispatch = None
    if task.get("status") == "queued":
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(
                int(task["id"]),
                error_code="DISPATCH_FAILED",
                error_summary=str(exc),
            )
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message="announcement insight backfill queued" if dispatch else "announcement insight task exists",
    )

@router.post("/analytics/announcement-insights/full-upgrade", tags=["analytics"])
def announcement_insights_full_upgrade_api(
    payload: AnnouncementFullUpgradeRequest,
    _: CurrentUser = Depends(admin_user),
):
    return success_response(
        data=upgrade_high_value_announcement_full_insights(
            limit=payload.limit,
            workers=payload.workers,
            min_full_score=payload.min_full_score,
            recent_days=payload.recent_days,
        ),
        message="high-value announcement full upgrade completed",
    )

@router.post("/analytics/announcement-insights/full-upgrade/async", tags=["analytics"])
def announcement_insights_full_upgrade_async_api(
    payload: AnnouncementFullUpgradeRequest,
    _: CurrentUser = Depends(admin_user),
):
    task = create_task_run(
        task_type="announcement.full_upgrade",
        payload={
            "limit": payload.limit,
            "workers": payload.workers,
            "min_full_score": payload.min_full_score,
            "recent_days": payload.recent_days,
        },
        idempotency_key=payload.idempotency_key,
    )
    dispatch = None
    if task.get("status") == "queued":
        try:
            dispatch = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(
                int(task["id"]),
                error_code="DISPATCH_FAILED",
                error_summary=str(exc),
            )
            raise HTTPException(status_code=503, detail=f"task dispatch failed: {exc}") from exc
    return success_response(
        data={"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch},
        message="announcement full upgrade queued" if dispatch else "announcement full upgrade task exists",
    )
