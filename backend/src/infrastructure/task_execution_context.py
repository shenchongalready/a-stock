from __future__ import annotations

import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from threading import Event, Lock, Thread
from typing import Callable, Iterator


_statement_timeout_ms: ContextVar[int | None] = ContextVar("task_statement_timeout_ms", default=None)

Clock = Callable[[], datetime]
CancellationCheck = Callable[[], bool]
LeaseRenewal = Callable[[], bool]


class TaskExecutionHalt(RuntimeError):
    """Control-flow base for cooperative task stops; never downgrade to item errors."""


class TaskCancellationRequested(TaskExecutionHalt):
    def __init__(self, *, task_id: int, stage: str) -> None:
        self.task_id = int(task_id)
        self.stage = str(stage)
        super().__init__(f"task {self.task_id} cancellation requested at {self.stage}")


class TaskDeadlineExceeded(TaskExecutionHalt):
    def __init__(
        self,
        *,
        task_id: int,
        stage: str,
        deadline_at: datetime,
        cutoff_at: datetime,
        observed_at: datetime,
    ) -> None:
        self.task_id = int(task_id)
        self.stage = str(stage)
        self.deadline_at = deadline_at
        self.cutoff_at = cutoff_at
        self.observed_at = observed_at
        super().__init__(
            f"task {self.task_id} deadline exceeded at {self.stage} "
            f"(cutoff={cutoff_at.isoformat()}, deadline={deadline_at.isoformat()})"
        )


class TaskLeaseLost(TaskExecutionHalt):
    def __init__(self, *, task_id: int, stage: str) -> None:
        self.task_id = int(task_id)
        self.stage = str(stage)
        super().__init__(f"task {self.task_id} execution lease lost at {self.stage}")


@dataclass
class _CancellationState:
    check: CancellationCheck
    poll_interval_seconds: float
    last_checked: float = float("-inf")
    requested: bool = False
    _lock: Lock = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._lock = Lock()

    def is_requested(self) -> bool:
        observed = time.monotonic()
        if observed - self.last_checked < self.poll_interval_seconds:
            return self.requested
        with self._lock:
            observed = time.monotonic()
            if observed - self.last_checked >= self.poll_interval_seconds:
                self.requested = bool(self.check())
                self.last_checked = observed
        return self.requested


@dataclass(frozen=True)
class _TaskDeadlineContext:
    task_id: int
    deadline_at: datetime | None
    cleanup_grace_seconds: float
    cancellation: _CancellationState
    clock: Clock


_task_deadline: ContextVar[_TaskDeadlineContext | None] = ContextVar("task_deadline", default=None)


@dataclass(frozen=True)
class _TaskExecutionLease:
    task_id: int
    execution_token: str


@dataclass(frozen=True)
class TaskLeaseRenewalHandle:
    lost: Event


_task_execution_lease: ContextVar[_TaskExecutionLease | None] = ContextVar("task_execution_lease", default=None)
_managed_task_claim: ContextVar[bool] = ContextVar("managed_task_claim", default=False)
_task_lease_lost: ContextVar[Event | None] = ContextVar("task_lease_lost", default=None)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _default_cleanup_grace_seconds() -> float:
    raw = os.getenv("TASK_DEADLINE_CLEANUP_GRACE_SECONDS", "30")
    try:
        return max(float(raw), 0.0)
    except (TypeError, ValueError):
        return 30.0


def _default_cancellation_poll_interval_seconds() -> float:
    raw = os.getenv("TASK_CANCELLATION_POLL_INTERVAL_SECONDS", "1")
    try:
        return max(float(raw), 0.0)
    except (TypeError, ValueError):
        return 1.0


def current_statement_timeout_ms() -> int | None:
    """Return the queue timeout capped by the task's budget at transaction start.

    The value is resolved for every transaction instead of when the worker enters
    the handler.  A late transaction therefore cannot spend beyond
    ``deadline_at - cleanup_grace`` merely because its queue policy is wider.
    """
    queue_timeout_ms = _statement_timeout_ms.get()
    remaining_ms = _remaining_deadline_ms(stage="db.transaction.begin")
    if remaining_ms is None:
        return queue_timeout_ms
    if queue_timeout_ms is None:
        return remaining_ms
    return min(queue_timeout_ms, remaining_ms)


@contextmanager
def task_statement_timeout(timeout_ms: int | None) -> Iterator[None]:
    normalized = max(int(timeout_ms), 1) if timeout_ms is not None else None
    token = _statement_timeout_ms.set(normalized)
    try:
        yield
    finally:
        _statement_timeout_ms.reset(token)


@contextmanager
def task_execution_lease_context(*, task_id: int, execution_token: str) -> Iterator[None]:
    """Bind every task-state write in this execution to one claimed generation."""

    lease = _TaskExecutionLease(task_id=int(task_id), execution_token=str(execution_token))
    token = _task_execution_lease.set(lease)
    try:
        yield
    finally:
        _task_execution_lease.reset(token)


@contextmanager
def managed_task_claim() -> Iterator[None]:
    """Tell the claim service that the runner will own binding and renewal."""

    token = _managed_task_claim.set(True)
    try:
        yield
    finally:
        _managed_task_claim.reset(token)


def is_managed_task_claim() -> bool:
    return _managed_task_claim.get()


def bind_task_execution_lease(*, task_id: int, execution_token: str) -> None:
    _task_execution_lease.set(_TaskExecutionLease(task_id=int(task_id), execution_token=str(execution_token)))


def clear_task_execution_lease(task_id: int) -> None:
    lease = _task_execution_lease.get()
    if lease is not None and lease.task_id == int(task_id):
        _task_execution_lease.set(None)


def current_task_execution_token(task_id: int) -> str | None:
    lease = _task_execution_lease.get()
    if lease is None or lease.task_id != int(task_id):
        return None
    return lease.execution_token


def task_execution_lease_lost() -> bool:
    lost = _task_lease_lost.get()
    return bool(lost and lost.is_set())


@contextmanager
def task_lease_renewal(
    *,
    task_id: int,
    renew: LeaseRenewal,
    interval_seconds: float,
    lease_seconds: float,
) -> Iterator[TaskLeaseRenewalHandle]:
    """Renew a claimed task lease from one runner-owned daemon thread.

    A false return means this generation lost its fence.  Renewal exceptions may
    be transient, but only until the locally known lease expiry.  Once that
    monotonic boundary is reached the generation fails closed even when the
    database could not answer, and all later state writes are suppressed.
    """

    stop = Event()
    lost = Event()
    renewal_interval = max(float(interval_seconds), 0.01)
    lease_duration = max(float(lease_seconds), 0.01)

    def _loop() -> None:
        local_expiry = time.monotonic() + lease_duration
        while True:
            remaining = local_expiry - time.monotonic()
            if remaining <= 0:
                lost.set()
                return
            if stop.wait(min(renewal_interval, remaining)):
                return
            try:
                renewed = renew()
            except Exception:  # noqa: BLE001 - transient renewal failures retry until lease expiry
                if time.monotonic() >= local_expiry:
                    lost.set()
                    return
                continue
            observed = time.monotonic()
            if observed >= local_expiry or not renewed:
                lost.set()
                return
            local_expiry = observed + lease_duration

    thread = Thread(target=_loop, name=f"task-lease-{int(task_id)}", daemon=True)
    thread.start()
    lost_token = _task_lease_lost.set(lost)
    try:
        yield TaskLeaseRenewalHandle(lost=lost)
    finally:
        _task_lease_lost.reset(lost_token)
        stop.set()
        thread.join(timeout=renewal_interval + 1.0)


@contextmanager
def task_deadline_context(
    *,
    task_id: int,
    deadline_at: datetime | None,
    cancellation_check: CancellationCheck,
    cleanup_grace_seconds: float | None = None,
    cancellation_poll_interval_seconds: float | None = None,
    clock: Clock = _utc_now,
) -> Iterator[None]:
    """Install the cooperative deadline inherited by nested calls and copied threads."""
    context = _TaskDeadlineContext(
        task_id=int(task_id),
        deadline_at=_as_aware(deadline_at),
        cleanup_grace_seconds=(
            _default_cleanup_grace_seconds()
            if cleanup_grace_seconds is None
            else max(float(cleanup_grace_seconds), 0.0)
        ),
        cancellation=_CancellationState(
            check=cancellation_check,
            poll_interval_seconds=(
                _default_cancellation_poll_interval_seconds()
                if cancellation_poll_interval_seconds is None
                else max(float(cancellation_poll_interval_seconds), 0.0)
            ),
        ),
        clock=clock,
    )
    token = _task_deadline.set(context)
    try:
        yield
    finally:
        _task_deadline.reset(token)


def task_checkpoint(stage: str) -> None:
    """Stop cooperatively before the next business write or expensive stage.

    Calls outside a task runner are intentionally no-ops so existing direct service
    callers retain their behavior. Worker execution always installs the context.
    """
    context = _task_deadline.get()
    if context is None:
        return
    if task_execution_lease_lost():
        raise TaskLeaseLost(task_id=context.task_id, stage=stage)
    if context.cancellation.is_requested():
        raise TaskCancellationRequested(task_id=context.task_id, stage=stage)
    task_deadline_checkpoint(stage)


def task_deadline_checkpoint(stage: str) -> None:
    """Check only the wall-clock budget, safe at transaction commit boundaries.

    Cancellation polling reads ``task_runs`` and therefore must not run while a
    session is already committing: doing so would recursively open another
    ``session_scope``.  Phase checkpoints keep both checks; the commit guard is
    intentionally deadline-only.
    """
    _remaining_deadline_ms(stage=stage)


@contextmanager
def task_cleanup_grace(exc: TaskDeadlineExceeded) -> Iterator[None]:
    """Spend only the reserved cleanup grace on terminal task bookkeeping.

    The normal task cutoff is ``deadline - grace``.  Once that cutoff raises, this
    context temporarily moves the transaction budget to the real deadline; database
    statement timeout and the before-commit checkpoint therefore remain bounded.
    """
    context = _task_deadline.get()
    if (
        context is None
        or context.deadline_at is None
        or context.task_id != exc.task_id
        or context.deadline_at != exc.deadline_at
    ):
        raise RuntimeError("cleanup grace requires the matching active task deadline context")
    cleanup_context = replace(context, cleanup_grace_seconds=0.0)
    token = _task_deadline.set(cleanup_context)
    try:
        task_deadline_checkpoint("task.cleanup_grace.begin")
        yield
    finally:
        _task_deadline.reset(token)


def _remaining_deadline_ms(*, stage: str) -> int | None:
    context = _task_deadline.get()
    if context is None or context.deadline_at is None:
        return None
    observed_at = _as_aware(context.clock())
    assert observed_at is not None
    cutoff_at = context.deadline_at - timedelta(seconds=context.cleanup_grace_seconds)
    remaining_ms = int((cutoff_at - observed_at).total_seconds() * 1000)
    if remaining_ms <= 0:
        raise TaskDeadlineExceeded(
            task_id=context.task_id,
            stage=stage,
            deadline_at=context.deadline_at,
            cutoff_at=cutoff_at,
            observed_at=observed_at,
        )
    return max(remaining_ms, 1)


__all__ = [
    "TaskCancellationRequested",
    "TaskDeadlineExceeded",
    "TaskExecutionHalt",
    "TaskLeaseLost",
    "TaskLeaseRenewalHandle",
    "bind_task_execution_lease",
    "clear_task_execution_lease",
    "current_task_execution_token",
    "current_statement_timeout_ms",
    "is_managed_task_claim",
    "managed_task_claim",
    "task_cleanup_grace",
    "task_checkpoint",
    "task_deadline_checkpoint",
    "task_deadline_context",
    "task_execution_lease_context",
    "task_execution_lease_lost",
    "task_lease_renewal",
    "task_statement_timeout",
]
