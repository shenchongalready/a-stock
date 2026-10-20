from fastapi import APIRouter, Depends, HTTPException, Query

from src.domain.schemas import (
    JobToggleRequest,
    NotificationSendReportRequest,
    NotificationTestRequest,
    PreMarketWorkflowRequest,
    ReportStatusUpdate,
)
from src.infrastructure.task_queue import enqueue_task_run
from src.api.response_models import (
    ApiEnvelope,
    NotificationChannel,
    NotificationLog,
    NotificationTestResult,
    ReportDetail,
    ReportRow,
    ReportRowWithInitialDetail,
    SchedulerRun,
    SchedulerStatus,
    SchedulerToggleResult,
    SendReportResult,
    TaskRunEnqueueResponse,
    TaskRunRow,
)
from src.infrastructure.responses import success_response
from src.api.auth_dependencies import admin_user, current_user
from src.services.ops.auth_service import CurrentUser
from src.services.account.account_workspace_service import assert_account_owned
from src.services.ops import config_service
from src.services.ops.notification_service import (
    list_available_channels,
    list_notification_logs,
    notify,
    notification_delivery_status,
    send_report_document,
)
from src.services.account.account_report_service import (
    get_user_report,
    latest_premarket_report,
    list_user_reports_with_first_detail,
    mark_user_report_status,
)
from src.services.data_sync.scheduler_service import (
    list_job_runs,
    scheduler_status,
    set_job_enabled,
    start_scheduler,
    stop_scheduler,
    trigger_job,
)
from src.services.data_sync.task_run_service import (
    create_task_run,
    get_task_run,
    list_task_runs,
    mark_task_failed,
    project_public_task_run,
    request_task_cancellation,
)
from src.services.data_sync.task_handlers import known_task_types

router = APIRouter()

def _current_user_task_payload(
    payload: dict | None,
    *,
    user: CurrentUser,
    account_id: int | None,
) -> dict:
    scoped = dict(payload or {})
    for key in ("family_id", "user_id", "created_by_user_id"):
        scoped.pop(key, None)
    scoped["family_id"] = user.id
    scoped["user_id"] = user.id
    if account_id is not None:
        scoped["account_id"] = account_id
    else:
        scoped.pop("account_id", None)
    return scoped

def _assert_llm_profile_scope(user_id: int, llm_profile_id: int | None) -> None:
    try:
        config_service.assert_llm_profile_usable(user_id, llm_profile_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

def _optional_int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="llm_profile_id must be an integer") from exc

def _enqueue_report_task(
    *,
    task_type: str,
    payload: dict,
    idempotency_key: str | None,
    queued_message: str,
    existing_message: str,
    max_retries: int = 1,
    timeout_seconds: int = 1800,
    created_by_user_id: int | None = None,
    account_id: int | None = None,
):
    task = create_task_run(
        task_type=task_type,
        payload=payload,
        idempotency_key=idempotency_key,
        max_retries=max_retries,
        retry_delay_seconds=60,
        timeout_seconds=timeout_seconds,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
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
        message=queued_message if dispatch else existing_message,
    )

@router.post("/reports/premarket/generate/async", tags=["reports"], responses={200: {"model": ApiEnvelope[TaskRunEnqueueResponse]}})
def generate_premarket_report_async_api(
    payload: PreMarketWorkflowRequest,
    user: CurrentUser = Depends(current_user),
):
    if payload.family_id is not None or payload.portfolio_id is not None:
        raise HTTPException(status_code=410, detail="legacy Family/Portfolio premarket scope is retired; use account_id")
    if payload.account_id is not None:
        try:
            assert_account_owned(user.id, payload.account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    _assert_llm_profile_scope(user.id, payload.llm_profile_id)
    return _enqueue_report_task(
        task_type="report.premarket",
        payload={
            "portfolio_id": None,
            "account_id": payload.account_id,
            "family_id": None,
            "user_id": user.id,
            "llm_profile_id": payload.llm_profile_id,
            "model": payload.model,
            "skip_llm": payload.skip_llm,
            "skip_notify": payload.skip_notify,
            "notify_channels": payload.notify_channels,
            "trade_date": payload.trade_date,
        },
        idempotency_key=(
            f"user:{user.id}:{payload.idempotency_key}"
            if payload.idempotency_key
            else None
        ),
        queued_message="premarket report queued",
        existing_message="premarket report task exists",
        created_by_user_id=user.id,
        account_id=payload.account_id,
    )

@router.get(
    "/reports",
    tags=["reports"],
    responses={200: {"model": ApiEnvelope[list[ReportRow | ReportRowWithInitialDetail]]}},
)
def list_reports_api(
    report_type: str | None = Query(default=None),
    account_id: int | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    status: str | None = Query(default=None),
    ts_code: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    include_first_detail: bool = Query(default=False),
    user: CurrentUser = Depends(current_user),
):
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=list_user_reports_with_first_detail(
            user.id,
            report_type=report_type,
            account_id=account_id,
            status=status,
            ts_code=ts_code,
            limit=limit,
            include_first_detail=include_first_detail,
        )
    )

@router.get("/reports/premarket/latest", tags=["reports"], responses={200: {"model": ApiEnvelope[ReportDetail]}})
def get_latest_premarket_report_api(
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    # PREMARKET-DATE-SEMANTICS ⑥(2026-07-16):当天用户报告优先 → 回退最新系统公共报告
    # (user_id IS NULL·调度产)——原「只查用户报告」让调度报告永远送不到;record 带 scope。
    record = latest_premarket_report(user.id, account_id=account_id)
    if record is None:
        raise HTTPException(status_code=404, detail="no premarket report yet")
    # K-5 契约:premarket 响应恒有 sector_digests(存量报告无该 section → 空数组诚实降级);
    # H3-1:meta 同恒有(存量无降级信息 → 非降级默认·不臆造 degraded);
    # SECTOR-DIGEST-COVERAGE:双覆盖率+llm_omitted 同恒有(无 section 存量=0 覆盖诚实)
    record.setdefault("sector_digests", [])
    record.setdefault(
        "sector_digests_meta",
        {
            "degraded": False,
            "degrade_reasons": [],
            "structural_coverage": {"covered": 0, "total": 12},
            "evidence_backed_coverage": {"covered": 0, "total": 12},
            "llm_omitted": 0,
        },
    )
    return success_response(data=record)

@router.get("/reports/{report_id}", tags=["reports"], responses={200: {"model": ApiEnvelope[ReportDetail]}})
def get_report_api(report_id: int, user: CurrentUser = Depends(current_user)):
    record = get_user_report(user.id, report_id)
    if record is None:
        raise HTTPException(status_code=404, detail="report not found")
    return success_response(data=record)

@router.put("/reports/{report_id}/status", tags=["reports"])
def update_report_status_api(
    report_id: int,
    payload: ReportStatusUpdate,
    user: CurrentUser = Depends(current_user),
):
    try:
        record = mark_user_report_status(user.id, report_id, payload.status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="report not found")
    return success_response(data=record, message="report status updated")

@router.get("/notifications/channels", tags=["notifications"], responses={200: {"model": ApiEnvelope[list[NotificationChannel]]}})
def list_notification_channels_api():
    return success_response(data=list_available_channels())

@router.get("/notifications/logs", tags=["notifications"], responses={200: {"model": ApiEnvelope[list[NotificationLog]]}})
def list_notification_logs_api(
    limit: int = Query(default=50, ge=1, le=200),
    channel: str | None = Query(default=None),
    status: str | None = Query(default=None),
    report_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(
        data=list_notification_logs(
            limit=limit,
            channel=channel,
            status=status,
            report_id=report_id,
            user_id=user.id,
            account_id=account_id,
        )
    )

@router.post("/notifications/test", tags=["notifications"], responses={200: {"model": ApiEnvelope[NotificationTestResult]}})
def test_notification_api(
    payload: NotificationTestRequest,
    user: CurrentUser = Depends(current_user),
):
    if payload.account_id is not None:
        try:
            assert_account_owned(user.id, payload.account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    results = notify(
        title=payload.title,
        content=payload.content,
        channels=payload.channels,
        family_id=user.id,
        user_id=user.id,
        account_id=payload.account_id,
    )
    return success_response(
        data={"results": results},
        message="notification test dispatched",
    )

@router.post("/notifications/send-report", tags=["notifications"], response_model=ApiEnvelope[SendReportResult])
def send_report_notification_api(
    payload: NotificationSendReportRequest,
    user: CurrentUser = Depends(current_user),
):
    report = get_user_report(user.id, payload.report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    result = send_report_document(report=report, channels=payload.channels)
    if notification_delivery_status(result.get("results") or []) == "SENT":
        mark_user_report_status(user.id, payload.report_id, "SENT")
    return success_response(data=result, message="report dispatched")

@router.get("/scheduler/status", tags=["scheduler"], responses={200: {"model": ApiEnvelope[SchedulerStatus]}})
def scheduler_status_api():
    return success_response(data=scheduler_status())

@router.post("/scheduler/start", tags=["scheduler"], responses={200: {"model": ApiEnvelope[SchedulerToggleResult]}})
def scheduler_start_api(_user: CurrentUser = Depends(admin_user)):
    return success_response(data=start_scheduler(), message="scheduler started")

@router.post("/scheduler/stop", tags=["scheduler"], responses={200: {"model": ApiEnvelope[SchedulerToggleResult]}})
def scheduler_stop_api(_user: CurrentUser = Depends(admin_user)):
    return success_response(data=stop_scheduler(), message="scheduler stopped")

@router.put("/scheduler/jobs/{name}/toggle", tags=["scheduler"])
def scheduler_toggle_job_api(
    name: str,
    payload: JobToggleRequest,
    _user: CurrentUser = Depends(admin_user),
):
    ok = set_job_enabled(name, payload.enabled)
    if not ok:
        raise HTTPException(status_code=404, detail="job not registered")
    return success_response(
        data={"name": name, "enabled": payload.enabled},
        message="job toggled",
    )

@router.post("/scheduler/jobs/{name}/trigger", tags=["scheduler"])
def scheduler_trigger_job_api(name: str, _user: CurrentUser = Depends(admin_user)):
    try:
        result = trigger_job(name)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return success_response(data=result, message="job triggered")

@router.get("/scheduler/runs", tags=["scheduler"], responses={200: {"model": ApiEnvelope[list[SchedulerRun]]}})
def scheduler_list_runs_api(
    limit: int = Query(default=50, ge=1, le=500),
    job_name: str | None = Query(default=None),
    status: str | None = Query(default=None),
):
    return success_response(
        data=list_job_runs(limit=limit, job_name=job_name, status=status)
    )

@router.get("/tasks/types", tags=["tasks"])
def list_task_types_api():
    return success_response(data={"task_types": known_task_types()})

@router.get("/tasks", tags=["tasks"], responses={200: {"model": ApiEnvelope[list[TaskRunRow]]}})
def list_tasks_api(
    limit: int = Query(default=50, ge=1, le=500),
    status: str | None = Query(default=None),
    task_type: str | None = Query(default=None),
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    if account_id is not None:
        try:
            assert_account_owned(user.id, account_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    tasks = list_task_runs(
        limit=limit,
        status=status,
        task_type=task_type,
        account_id=account_id,
        created_by_user_id=None if user.is_admin else user.id,
        include_system=user.is_admin,
        use_cache=True,
    )
    return success_response(data=[project_public_task_run(task) for task in tasks])

@router.get("/tasks/{task_id}", tags=["tasks"], responses={200: {"model": ApiEnvelope[TaskRunRow]}})
def get_task_api(task_id: int, user: CurrentUser = Depends(current_user)):
    task = get_task_run(task_id)
    if task is None or (
        not user.is_admin and int(task.get("created_by_user_id") or 0) != user.id
    ):
        raise HTTPException(status_code=404, detail="task not found")
    return success_response(data=project_public_task_run(task))

@router.post("/tasks/{task_id}/cancel", tags=["tasks"], responses={200: {"model": ApiEnvelope[TaskRunRow]}})
def cancel_task_api(task_id: int, user: CurrentUser = Depends(current_user)):
    existing = get_task_run(task_id)
    if existing is None or (
        not user.is_admin and int(existing.get("created_by_user_id") or 0) != user.id
    ):
        raise HTTPException(status_code=404, detail="task not found")
    task = request_task_cancellation(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="queued or running task not found")
    return success_response(
        data=project_public_task_run(task),
        message="task cancellation requested",
    )
