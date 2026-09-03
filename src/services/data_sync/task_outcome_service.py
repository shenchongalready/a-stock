"""Central child-task outcome boundary for aggregate task handlers.

Child handlers historically returned heterogeneous dictionaries.  Parent
pipelines must not infer success from dictionary truthiness: this module owns
the closed failure/cancellation signal set and the public-error boundary.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
from numbers import Number
from typing import Any, Callable, Mapping

from src.services.data_sync.task_error_service import (
    _TrustedTaskErrorReferenceCarrier,
    new_task_error_reference,
    sanitize_task_error_summary,
)


logger = logging.getLogger(__name__)

_FAILURE_STATUSES = frozenset({"failed", "error", "partial", "unavailable"})
_TERMINAL_FAILURE_STATUSES = frozenset({"failed", "error", "unavailable"})


@dataclass(frozen=True)
class TaskTerminalSchema:
    """Closed terminal-result rules for one task class."""

    name: str
    require_ok_true: bool = False
    require_complete_counts: bool = False
    require_children_complete: bool = False
    allowed_statuses: frozenset[str] = frozenset()


_BASIC_SCHEMA = TaskTerminalSchema("basic")
_BATCH_SCHEMA = TaskTerminalSchema("batch", require_complete_counts=True)
_PIPELINE_SCHEMA = TaskTerminalSchema(
    "pipeline",
    require_ok_true=True,
    require_children_complete=True,
)
_AVAILABILITY_SCHEMA = TaskTerminalSchema(
    "read_only_availability",
    allowed_statuses=frozenset({"ok", "partial", "insufficient_data"}),
)

TASK_TERMINAL_SCHEMAS: dict[str, TaskTerminalSchema] = {
    "data.catchup_once": _BATCH_SCHEMA,
    "data.historical_backfill_once": _BATCH_SCHEMA,
    "factor.snapshot_backfill": _BATCH_SCHEMA,
    "factor.history_backfill": _BATCH_SCHEMA,
    "market.research_snapshot_pipeline": _PIPELINE_SCHEMA,
    "event.postmarket_pipeline": _PIPELINE_SCHEMA,
    "factor.direction_monitor": _AVAILABILITY_SCHEMA,
    "research.derived_freshness": _AVAILABILITY_SCHEMA,
}


class TaskResultContractError(RuntimeError):
    """Typed terminal error raised before a task can be marked succeeded."""

    def __init__(self, task_type: str, reason: str) -> None:
        self.task_type = str(task_type)
        self.reason = str(reason)
        super().__init__(f"task result contract failed: {self.reason}")


class ChildOutcomeState(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class ChildOutcome:
    state: ChildOutcomeState
    reason: str
    public_summary: str | None = None
    reference_id: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.state is ChildOutcomeState.SUCCEEDED

    @property
    def failed(self) -> bool:
        return self.state is ChildOutcomeState.FAILED

    @property
    def cancelled(self) -> bool:
        return self.state is ChildOutcomeState.CANCELLED


class ChildTaskFailed(RuntimeError, _TrustedTaskErrorReferenceCarrier):
    """Safe parent-facing exception for one or more failed child outcomes."""

    def __init__(
        self,
        outcome: ChildOutcome,
        *,
        failed_count: int = 1,
        terminal_result: Mapping[str, Any] | None = None,
    ) -> None:
        if not outcome.failed:
            raise ValueError("ChildTaskFailed requires a failed outcome")
        self.outcome = outcome
        self.failed_count = max(int(failed_count), 1)
        self.terminal_result = dict(terminal_result or {})
        super().__init__(outcome.public_summary or "A required child task failed.")

    @property
    def task_error_reference_id(self) -> str | None:
        return self.outcome.reference_id


def validate_task_result(task_type: str, result: Any) -> Mapping[str, Any]:
    """Validate a handler result before the runner publishes success.

    Every task receives the closed explicit-failure checks. Aggregate classes
    additionally prove count conservation, child completion, no residual
    RUNNING units, and any self-declared required-artifact DoD.
    """

    schema = TASK_TERMINAL_SCHEMAS.get(str(task_type), _BASIC_SCHEMA)
    if not isinstance(result, Mapping):
        raise TaskResultContractError(task_type, "result_not_mapping")
    if result.get("cancelled") is True:
        raise TaskResultContractError(task_type, "cancelled_result_reached_success_boundary")
    for field in ("ok", "success"):
        if result.get(field) is False:
            raise TaskResultContractError(task_type, f"{field}_false")
    for field in ("failed", "failed_count"):
        if _has_failure_value(result.get(field)):
            raise TaskResultContractError(task_type, f"{field}_nonzero")

    status = str(result.get("status") or "").strip().lower()
    if status in _TERMINAL_FAILURE_STATUSES and status not in schema.allowed_statuses:
        raise TaskResultContractError(task_type, f"status_{status}")
    if schema.allowed_statuses and status and status not in schema.allowed_statuses:
        raise TaskResultContractError(task_type, f"status_{status}_not_allowed")
    if schema.require_ok_true and result.get("ok") is not True:
        raise TaskResultContractError(task_type, "ok_true_required")

    _validate_running_units(task_type, result)
    _validate_required_artifacts(task_type, result)
    _validate_complete_counts(task_type, result)
    if schema.require_children_complete:
        _validate_children(task_type, result)
    return result


def _validate_running_units(task_type: str, result: Mapping[str, Any]) -> None:
    for field in ("running", "running_count", "stale", "stale_count"):
        if _has_failure_value(result.get(field)):
            raise TaskResultContractError(task_type, f"{field}_nonzero")
    for field in ("status_counts", "unit_status_counts", "unit_counts", "counts"):
        status_counts = result.get(field)
        if not isinstance(status_counts, Mapping):
            continue
        running = status_counts.get("running")
        if running is None:
            running = status_counts.get("RUNNING")
        if _has_failure_value(running):
            raise TaskResultContractError(task_type, f"{field}_running_nonzero")
        stale = status_counts.get("stale")
        if stale is None:
            stale = status_counts.get("STALE")
        if _has_failure_value(stale):
            raise TaskResultContractError(task_type, f"{field}_stale_nonzero")


def _validate_required_artifacts(task_type: str, result: Mapping[str, Any]) -> None:
    artifacts = result.get("required_artifacts")
    if artifacts is None:
        return
    if not isinstance(artifacts, Mapping):
        raise TaskResultContractError(task_type, "required_artifacts_not_mapping")
    for name, evidence in artifacts.items():
        present = evidence
        if isinstance(evidence, Mapping):
            present = evidence.get("present")
            if evidence.get("required") is False:
                continue
            if "minimum" in evidence or "actual" in evidence:
                minimum = _exact_nonnegative_int(evidence.get("minimum"))
                actual = _exact_nonnegative_int(evidence.get("actual"))
                if minimum is None or actual is None:
                    raise TaskResultContractError(
                        task_type,
                        f"required_artifact_floor_invalid:{name}",
                    )
                if actual < minimum:
                    reason = "output_empty" if actual == 0 else "output_below_floor"
                    raise TaskResultContractError(
                        task_type,
                        f"{reason}:{name}:actual={actual}:minimum={minimum}",
                    )
        if present is not True:
            raise TaskResultContractError(task_type, f"required_artifact_missing:{name}")


def _validate_complete_counts(task_type: str, result: Mapping[str, Any]) -> None:
    pairs = (
        ("planned", "processed"),
        ("planned_count", "processed_count"),
        ("ts_code_count", "processed_count"),
    )
    for planned_key, processed_key in pairs:
        if planned_key in result and processed_key in result:
            planned = _exact_nonnegative_int(result.get(planned_key))
            processed = _exact_nonnegative_int(result.get(processed_key))
            if planned is None or processed is None or planned != processed:
                raise TaskResultContractError(
                    task_type,
                    f"count_mismatch:{planned_key}={result.get(planned_key)!r}:"
                    f"{processed_key}={result.get(processed_key)!r}",
                )
    if "action_count" in result:
        planned = _exact_nonnegative_int(result.get("action_count"))
        ok_count = _exact_nonnegative_int(result.get("ok_count"))
        failed_count = _exact_nonnegative_int(result.get("failed_count"))
        if None in (planned, ok_count, failed_count) or planned != ok_count + failed_count:
            raise TaskResultContractError(task_type, "action_count_not_accounted")


def _validate_children(task_type: str, result: Mapping[str, Any]) -> None:
    children = result.get("results")
    expected = _exact_nonnegative_int(result.get("step_count"))
    if expected is None or not isinstance(children, list) or len(children) != expected:
        raise TaskResultContractError(task_type, "pipeline_step_count_mismatch")
    for index, child in enumerate(children):
        if not isinstance(child, Mapping) or child.get("ok") is not True:
            raise TaskResultContractError(task_type, f"pipeline_child_failed:{index}")


def _exact_nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    return None


def classify_child_result(
    result: Any,
    *,
    task_id: int,
    parent_task_type: str,
    child_task_type: str,
) -> ChildOutcome:
    """Classify one returned child value without truthiness shortcuts.

    ``degraded=true`` is intentionally not a failure signal.  A usable degraded
    mapping succeeds when none of the explicit cancellation/failure signals is
    present.
    """

    if not isinstance(result, Mapping):
        return _reported_failure(
            result,
            reason="invalid_result",
            task_id=task_id,
            parent_task_type=parent_task_type,
            child_task_type=child_task_type,
        )
    if result.get("cancelled") is True:
        return ChildOutcome(ChildOutcomeState.CANCELLED, "cancelled")
    if result.get("ok") is False:
        return _reported_failure(
            result,
            reason="ok_false",
            task_id=task_id,
            parent_task_type=parent_task_type,
            child_task_type=child_task_type,
        )
    if result.get("success") is False:
        return _reported_failure(
            result,
            reason="success_false",
            task_id=task_id,
            parent_task_type=parent_task_type,
            child_task_type=child_task_type,
        )
    for field in ("failed", "failed_count"):
        if _has_failure_value(result.get(field)):
            return _reported_failure(
                result,
                reason=f"{field}_nonzero",
                task_id=task_id,
                parent_task_type=parent_task_type,
                child_task_type=child_task_type,
            )
    status = str(result.get("status") or "").strip().lower()
    if status in _FAILURE_STATUSES:
        return _reported_failure(
            result,
            reason=f"status_{status}",
            task_id=task_id,
            parent_task_type=parent_task_type,
            child_task_type=child_task_type,
        )
    return ChildOutcome(ChildOutcomeState.SUCCEEDED, "usable_result")


def child_exception_outcome(
    exception: BaseException,
    *,
    task_id: int,
    parent_task_type: str,
    child_task_type: str,
) -> ChildOutcome:
    """Log the active raw child exception and return only a safe reference."""

    reference_id = new_task_error_reference()
    logger.exception(
        "task exception task_id=%s task_type=%s phase=%s reference_id=%s",
        int(task_id),
        parent_task_type,
        f"child:{child_task_type}",
        reference_id,
    )
    public_summary = sanitize_task_error_summary(
        "CHILD_TASK_FAILED",
        str(exception),
        reference_id=reference_id,
    )
    return ChildOutcome(ChildOutcomeState.FAILED, "exception", public_summary, reference_id)


def missing_child_handler_outcome(
    *,
    task_id: int,
    parent_task_type: str,
    child_task_type: str,
) -> ChildOutcome:
    reference_id = new_task_error_reference()
    logger.error(
        "child handler missing task_id=%s parent_task_type=%s child_task_type=%s reference_id=%s",
        int(task_id),
        parent_task_type,
        child_task_type,
        reference_id,
    )
    return ChildOutcome(
        ChildOutcomeState.FAILED,
        "handler_missing",
        sanitize_task_error_summary("CHILD_HANDLER_MISSING", "handler missing", reference_id=reference_id),
        reference_id,
    )


def reset_never_dispatched_failure(
    *,
    task_id: int,
    idempotency_key: str,
    task_type: str,
    created_by_user_id: int | None,
    account_id: int | None,
    expected_payload: str,
    compare_and_swap: Callable[[str, dict[str, Any]], dict[str, Any] | None],
) -> dict[str, Any] | None:
    """CAS a never-executed broker failure back to a clean queued row."""

    return compare_and_swap(
        """
        UPDATE task_runs
        SET status = 'queued',
            current_stage = NULL,
            progress_current = 0,
            progress_total = NULL,
            cancellation_requested = false,
            result = NULL,
            error_code = NULL,
            error_summary = NULL,
            scheduled_at = now(),
            started_at = NULL,
            finished_at = NULL,
            deadline_at = NULL,
            last_heartbeat_at = NULL,
            execution_token = NULL,
            worker_id = NULL,
            lease_expires_at = NULL,
            updated_at = now()
        WHERE id = :task_id
          AND idempotency_key = :idempotency_key
          AND task_type = :task_type
          AND created_by_user_id IS NOT DISTINCT FROM :created_by_user_id
          AND account_id IS NOT DISTINCT FROM :account_id
          AND payload = CAST(:expected_payload AS jsonb)
          AND status = 'failed'
          AND error_code = 'DISPATCH_FAILED'
          AND run_generation = 0
          AND started_at IS NULL
          AND execution_token IS NULL
          AND worker_id IS NULL
          AND lease_expires_at IS NULL
        RETURNING *
        """,
        {
            "task_id": int(task_id),
            "idempotency_key": idempotency_key,
            "task_type": task_type,
            "created_by_user_id": created_by_user_id,
            "account_id": account_id,
            "expected_payload": expected_payload,
        },
    )


def is_never_dispatched_failure(task: Mapping[str, Any]) -> bool:
    return (
        task.get("status") == "failed"
        and task.get("error_code") == "DISPATCH_FAILED"
        and int(task.get("run_generation") or 0) == 0
        and task.get("started_at") is None
        and task.get("execution_token") is None
        and task.get("worker_id") is None
        and task.get("lease_expires_at") is None
    )


def _reported_failure(
    result: Any,
    *,
    reason: str,
    task_id: int,
    parent_task_type: str,
    child_task_type: str,
) -> ChildOutcome:
    reference_id = new_task_error_reference()
    logger.warning(
        "child reported failure task_id=%s parent_task_type=%s child_task_type=%s reason=%s "
        "reference_id=%s raw_result=%r",
        int(task_id),
        parent_task_type,
        child_task_type,
        reason,
        reference_id,
        result,
    )
    public_summary = sanitize_task_error_summary(
        "CHILD_TASK_FAILED",
        repr(result),
        reference_id=reference_id,
    )
    return ChildOutcome(ChildOutcomeState.FAILED, reason, public_summary, reference_id)


def _has_failure_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (Number, Decimal)):
        try:
            return value > 0
        except (InvalidOperation, TypeError, ValueError):
            return True
    if isinstance(value, (str, bytes, Mapping, list, tuple, set, frozenset)):
        return len(value) > 0
    return bool(value)


__all__ = [
    "ChildOutcome",
    "ChildOutcomeState",
    "ChildTaskFailed",
    "TASK_TERMINAL_SCHEMAS",
    "TaskResultContractError",
    "TaskTerminalSchema",
    "child_exception_outcome",
    "classify_child_result",
    "is_never_dispatched_failure",
    "missing_child_handler_outcome",
    "reset_never_dispatched_failure",
    "validate_task_result",
]
