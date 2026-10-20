from __future__ import annotations

import logging
import time
from contextlib import ExitStack
from typing import Any

from src.config import task_reliability_config
from src.infrastructure.task_queue import configure_dramatiq_broker
from src.infrastructure.task_execution_context import (
    TaskCancellationRequested,
    TaskDeadlineExceeded,
    TaskLeaseLost,
    managed_task_claim,
    task_checkpoint,
    task_cleanup_grace,
    task_deadline_context,
    task_execution_lease_context,
    task_execution_lease_lost,
    task_lease_renewal,
    task_statement_timeout,
)
from src.infrastructure.tenant_context import (
    DB_ROLE_BYPASS,
    DB_ROLE_RUNTIME,
    db_role_context,
    reset_current_user_id,
    set_current_user_id,
)
from src.services.data_sync.task_handlers import get_task_handler
from src.services.data_sync.task_error_service import capture_task_exception
from src.services.data_sync.task_outcome_service import validate_task_result
from src.services.data_sync.task_execution_policy import (
    QUEUE_ALERT,
    QUEUE_BACKFILL,
    QUEUE_DEFAULT,
    QUEUE_INGEST,
    QUEUE_INTERACTIVE,
    QUEUE_LLM,
    get_task_execution_policy,
)
from src.services.data_sync.task_run_service import (
    get_task_run,
    is_task_cancellation_requested,
    mark_task_cancelled,
    mark_task_failed,
    mark_task_running,
    mark_task_retry_queued,
    mark_task_succeeded,
    renew_task_lease,
)
from src.services.data_sync.worker_health_service import record_worker_heartbeat, start_worker_heartbeat_thread


logger = logging.getLogger(__name__)
configure_dramatiq_broker()
start_worker_heartbeat_thread()

NEEDS_BYPASS_TASK_TYPES = {
    "alert.evaluation",
    "alert.watch_conditions_backfill",
    "data.catchup_once",
    "data.historical_backfill_once",
    "factor_science.periodic_research",
    "fundamental.incremental_sync",
    "market.signal_backfill",
    "news.theme_tagging",
    "report.event_driven",
    "report.premarket",
    "report.stock_analysis",
}

SHOULD_SCOPE_TASK_TYPES = {
    "event.market_signal_backfill",
    "event.market_signal_sync",
    "market.holding_sync",
    "news.event_ingest",
    "news.incremental_sync",
    "portfolio.risk_snapshot",
    "shadow_account.analyze",
    "trade_journal.analyze",
}


def _payload_user_id(payload: dict[str, Any]) -> int | None:
    value = payload.get("user_id") or payload.get("created_by_user_id")
    if value in (None, ""):
        return None
    return int(value)


def _run_handler_with_tenant_context(
    handler: Any,
    task_id: int,
    task_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    with ExitStack() as stack:
        if task_type in NEEDS_BYPASS_TASK_TYPES:
            stack.enter_context(db_role_context(DB_ROLE_BYPASS))
        elif task_type in SHOULD_SCOPE_TASK_TYPES:
            user_id = _payload_user_id(payload)
            if user_id is not None:
                stack.enter_context(db_role_context(DB_ROLE_RUNTIME))
                token = set_current_user_id(user_id)
                stack.callback(reset_current_user_id, token)
        return handler(task_id, payload)


def run_task_inline(task_id: int) -> dict[str, Any]:
    task = get_task_run(task_id)
    if task is None:
        raise ValueError(f"task_run {task_id} not found")

    if is_task_cancellation_requested(task_id):
        return mark_task_cancelled(task_id, result={"reason": "cancelled before start"}) or {}

    with managed_task_claim():
        running = mark_task_running(task_id, stage="starting")
    if running is None:
        latest = get_task_run(task_id)
        if latest and latest.get("status") == "cancelled":
            return latest
        raise ValueError(f"task_run {task_id} cannot be started")

    execution_token = str(running.get("execution_token") or "")
    if not execution_token:
        # Unit-test/rolling compatibility only. Migration-106 claims always set a
        # token; production state writes fail closed when no token is present.
        logger.warning("task claim returned without execution token task_id=%s", task_id)
        return _run_claimed_task(task_id, task, running)

    with task_execution_lease_context(task_id=task_id, execution_token=execution_token), task_lease_renewal(
        task_id=task_id,
        interval_seconds=task_reliability_config.TASK_RUN_LEASE_RENEW_INTERVAL_SECONDS,
        lease_seconds=task_reliability_config.TASK_RUN_LEASE_SECONDS,
        renew=lambda: renew_task_lease(
            task_id,
            execution_token=execution_token,
            lease_seconds=task_reliability_config.TASK_RUN_LEASE_SECONDS,
        )
        is not None,
    ):
        return _run_claimed_task(task_id, task, running)


def _run_claimed_task(task_id: int, task: dict[str, Any], running: dict[str, Any]) -> dict[str, Any]:

    task_type = str(task.get("task_type") or "")
    handler = get_task_handler(task_type)
    if handler is None:
        return mark_task_failed(
            task_id,
            error_code="UNKNOWN_TASK_TYPE",
            error_summary=f"Unknown task_type: {task.get('task_type')}",
        ) or {}

    payload = task.get("payload") or {}
    execution_policy = get_task_execution_policy(task_type)
    with task_statement_timeout(execution_policy.statement_timeout_ms), task_deadline_context(
        task_id=task_id,
        deadline_at=running.get("deadline_at"),
        cancellation_check=lambda: is_task_cancellation_requested(task_id),
    ):
        try:
            task_checkpoint("runner.start")
            result = _run_handler_with_tenant_context(
                handler,
                task_id,
                task_type,
                payload,
            )
            task_checkpoint("runner.complete")
            if isinstance(result, dict) and result.get("cancelled"):
                return get_task_run(task_id) or result
            if is_task_cancellation_requested(task_id):
                return mark_task_cancelled(task_id, result={"reason": "cancelled during execution"}) or {}
            validate_task_result(task_type, result)
            return mark_task_succeeded(task_id, result=result) or {}
        except TaskCancellationRequested as exc:
            return mark_task_cancelled(
                task_id,
                result={"reason": "cancellation requested", "stage": exc.stage},
            ) or {}
        except TaskLeaseLost:
            logger.warning("task execution lease lost; suppressing terminal write task_id=%s", task_id)
            return get_task_run(task_id) or {}
        except TaskDeadlineExceeded as exc:
            with task_cleanup_grace(exc):
                return mark_task_failed(
                    task_id,
                    error_code="TASK_DEADLINE_EXCEEDED",
                    error_summary=str(exc),
                    result={
                        "stage": exc.stage,
                        "cutoff_at": exc.cutoff_at.isoformat(),
                        "deadline_at": exc.deadline_at.isoformat(),
                    },
                ) or {}
        except Exception as exc:  # noqa: BLE001
            if task_execution_lease_lost():
                logger.warning("task failed after lease loss; suppressing terminal write task_id=%s", task_id)
                return get_task_run(task_id) or {}
            return _handle_task_exception(task_id, task_type, exc)


def _handle_task_exception(task_id: int, task_type: str, exc: Exception) -> dict[str, Any]:
    error_summary = capture_task_exception(
        logger,
        exc,
        task_id=task_id,
        task_type=task_type,
        phase="execution",
    )
    terminal_result = getattr(exc, "terminal_result", None)
    retry = mark_task_retry_queued(
        task_id,
        error_code=type(exc).__name__,
        error_summary=error_summary,
        result=terminal_result if isinstance(terminal_result, dict) else None,
    )
    if retry is not None:
        try:
            from src.infrastructure.task_queue import enqueue_task_run

            delay_ms = int(retry.get("retry_delay_seconds") or 0) * 1000
            enqueue_task_run(task_id, delay_ms=delay_ms)
        except Exception as dispatch_exc:  # noqa: BLE001
            dispatch_error_summary = capture_task_exception(
                logger,
                dispatch_exc,
                task_id=task_id,
                task_type=task_type,
                phase="retry_dispatch",
                error_code="RETRY_DISPATCH_FAILED",
            )
            return mark_task_failed(
                task_id,
                error_code="RETRY_DISPATCH_FAILED",
                error_summary=dispatch_error_summary,
                queued_only=True,
            ) or {}
        return retry
    return mark_task_failed(
        task_id,
        error_code=type(exc).__name__,
        error_summary=error_summary,
        result=terminal_result if isinstance(terminal_result, dict) else None,
        allow_queued=False,
    ) or {}


try:
    import dramatiq
except ImportError as exc:  # pragma: no cover - exercised only without infra extra
    raise RuntimeError("Dramatiq support requires installing the infra extra") from exc


def _run_task_actor(task_id: int, queue_name: str) -> None:
    # B-P1-8 ①b:worker 观测=★只钩 task runner 外层计时(per 队列时长直方图+queue delay+
    # 终态计数)。★分工界(与 Codex-Dev Phase B):handler 内部 checkpoint/分段计时归 Phase B
    # 的 workers/handlers 面——本钩不进 run_task_inline 内部;Phase B 若需请求级累加器,用
    # metrics.begin_observation/end_observation 接口(本钩已 begin·handler 内 record_* 即累加)。
    from src.infrastructure.metrics import begin_observation, end_observation, init_metrics

    init_metrics("worker")  # 幂等·首任务时定 role+起 flush 线程(模块级不调=pytest 导入零后台线程)
    task_id_int = int(task_id)
    queue_label = str(queue_name or "default")
    record_worker_heartbeat(event="task_start", task_id=task_id_int, queue_name=queue_name)
    started = time.perf_counter()
    token = begin_observation("task", f"task:{task_id_int}")
    outcome: dict[str, Any] | None = None
    try:
        outcome = run_task_inline(task_id_int)
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        end_observation(token)
        try:
            _observe_task_outcome(queue_label, elapsed_ms, outcome)
        except Exception:  # noqa: BLE001 - 观测失败不影响任务终态
            logger.warning("task metrics observe failed task_id=%s", task_id_int, exc_info=True)
        record_worker_heartbeat(event="task_done", task_id=task_id_int, queue_name=queue_name)


def _observe_task_outcome(queue_label: str, elapsed_ms: float, outcome: dict[str, Any] | None) -> None:
    """终态分类计数(timeout/cancel/deadline 按终态行归类)+ queue delay(scheduled→started)。"""
    from src.infrastructure.metrics import get_registry

    registry = get_registry()
    registry.histogram_observe("task_duration_ms", (queue_label,), elapsed_ms)
    status = str((outcome or {}).get("status") or "crashed")
    registry.counter_inc("task_outcomes", (queue_label, status))
    error_code = str((outcome or {}).get("error_code") or "")
    if error_code == "TimeoutError":
        registry.counter_inc("task_timeouts", (queue_label,))
    if "DEADLINE" in error_code.upper():
        registry.counter_inc("task_deadline_exceeded", (queue_label,))
    if status == "cancelled":
        registry.counter_inc("task_cancels", (queue_label,))
    scheduled_at = (outcome or {}).get("scheduled_at")
    started_at = (outcome or {}).get("started_at")
    if scheduled_at and started_at:
        try:
            delay_s = (started_at - scheduled_at).total_seconds()
            if delay_s >= 0:
                registry.histogram_observe("task_queue_delay_ms", (queue_label,), delay_s * 1000)
        except (TypeError, AttributeError):
            pass  # 驱动返回非 datetime 形(字符串等)→ 不计(诚实缺失·不猜格式)


@dramatiq.actor(queue_name=QUEUE_DEFAULT, max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_task_by_id(task_id: int) -> None:
    """Compatibility actor for messages queued before the six-queue rollout."""
    _run_task_actor(task_id, QUEUE_DEFAULT)


@dramatiq.actor(queue_name=QUEUE_INTERACTIVE, max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_task_interactive(task_id: int) -> None:
    _run_task_actor(task_id, QUEUE_INTERACTIVE)


@dramatiq.actor(queue_name=QUEUE_ALERT, max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_task_alert(task_id: int) -> None:
    _run_task_actor(task_id, QUEUE_ALERT)


@dramatiq.actor(queue_name=QUEUE_INGEST, max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_task_ingest(task_id: int) -> None:
    _run_task_actor(task_id, QUEUE_INGEST)


@dramatiq.actor(queue_name=QUEUE_LLM, max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_task_llm(task_id: int) -> None:
    _run_task_actor(task_id, QUEUE_LLM)


@dramatiq.actor(queue_name=QUEUE_BACKFILL, max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_task_backfill(task_id: int) -> None:
    _run_task_actor(task_id, QUEUE_BACKFILL)


@dramatiq.actor(queue_name=QUEUE_DEFAULT, max_retries=0, time_limit=24 * 60 * 60 * 1000)
def run_task_default(task_id: int) -> None:
    _run_task_actor(task_id, QUEUE_DEFAULT)


_TASK_ACTORS = {
    QUEUE_INTERACTIVE: run_task_interactive,
    QUEUE_ALERT: run_task_alert,
    QUEUE_INGEST: run_task_ingest,
    QUEUE_LLM: run_task_llm,
    QUEUE_BACKFILL: run_task_backfill,
    QUEUE_DEFAULT: run_task_default,
}


def task_actor_for_queue(queue_name: str):  # noqa: ANN201 - Dramatiq actor proxy
    actor = _TASK_ACTORS.get(str(queue_name or ""))
    if actor is None:
        logger.warning("unknown task queue; using default actor queue_name=%s", queue_name)
        return run_task_default
    return actor


@dramatiq.actor(max_retries=3, time_limit=60 * 1000)
def capture_llm_raw(payload: dict) -> None:
    """O-C RAWCAP(2026-07-14):承重 LLM 原文异步落库——热路径只入队,写在 worker 侧;
    重试 3 次后进 broker 死信(取证 best-effort·缺口经 system_health 数据态信号可见)。"""
    from src.services.llm.llm_raw_capture_service import insert_llm_raw_capture

    insert_llm_raw_capture(payload)
