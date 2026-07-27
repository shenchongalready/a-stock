from __future__ import annotations

import logging
import re
from typing import Any

import pytest

from src.services.data_sync import task_error_service, task_run_service


pytestmark = pytest.mark.unit

_REFERENCE_RE = re.compile(r"TASK-ERR-[A-F0-9]{32}")


@pytest.mark.parametrize(
    ("dangerous", "forbidden"),
    [
        (
            'Traceback (most recent call last):\n  File "/Users/alice/project/worker.py", line 9\nboom',
            ("Traceback", "/Users/alice", "worker.py"),
        ),
        ("cannot read /tmp/private/upload.csv", ("/tmp/private", "upload.csv")),
        (r"cannot read C:\Users\alice\secret.csv", (r"C:\Users", "secret.csv")),
        (r"cannot read \\fileserver\private\secret.csv", (r"\\fileserver", "secret.csv")),
        (
            "postgresql://admin:pw@db.internal/astock",
            ("postgresql://", "admin", "astock"),
        ),
        ("redis://:pw@cache.internal:6379/0", ("redis://", "cache.internal")),
        (
            "minio://objects.internal/reports access_key=admin secret_key=hidden",
            ("minio://", "objects.internal", "access_key", "secret_key"),
        ),
        ("SELECT password FROM app_users WHERE token='top-secret'", ("SELECT", "password", "top-secret")),
        ("line one\nline two\nsecret=hidden\ntoken=hidden", ("line one", "secret", "token")),
        ("x" * 3000, ("x" * 80,)),
    ],
)
def test_unknown_summary_blocks_every_sensitive_class(dangerous: str, forbidden: tuple[str, ...]) -> None:
    public = task_error_service.sanitize_task_error_summary("RuntimeError", dangerous)

    assert public.startswith("Task failed unexpectedly. Reference: TASK-ERR-")
    assert _REFERENCE_RE.search(public)
    assert "\n" not in public and len(public) < 100
    for value in forbidden:
        assert value not in public


@pytest.mark.parametrize("error_code", ["RuntimeError", "ValueError"])
def test_unknown_single_line_exception_text_is_never_passed_through(error_code: str) -> None:
    raw = "unique harmless-looking but unapproved detail 82917"
    public = task_error_service.sanitize_task_error_summary(error_code, raw)

    assert raw not in public
    assert _REFERENCE_RE.search(public)


def test_caller_cannot_inject_an_unsafe_reference_id() -> None:
    public = task_error_service.sanitize_task_error_summary(
        "RuntimeError",
        "failure",
        reference_id="/Users/alice/private token=hidden",
    )

    assert _REFERENCE_RE.search(public)
    assert "/Users" not in public and "token" not in public


@pytest.mark.parametrize(
    ("error_code", "raw", "expected"),
    [
        (
            "ValueError",
            "unsupported file extension: expected .csv/.xlsx/.xls",
            "The uploaded file type is not supported; use CSV or Excel.",
        ),
        (
            "FileNotFoundError",
            "trade journal file not found: /Users/alice/private.csv",
            "The uploaded trade journal is unavailable; upload it again.",
        ),
        (
            "ValueError",
            "invalid date: 2026-99-91",
            "The task contains an invalid date.",
        ),
    ],
)
def test_known_user_input_errors_use_fixed_actionable_allowlist(
    error_code: str,
    raw: str,
    expected: str,
) -> None:
    public = task_error_service.sanitize_task_error_summary(error_code, raw)

    assert public == expected
    assert raw not in public


@pytest.mark.parametrize(
    ("error_code", "raw", "expected"),
    [
        ("ValueError", "invalid date: 2026-99-91", "The task contains an invalid date."),
        (
            "FileNotFoundError",
            "trade journal file not found: /Users/alice/private.csv",
            "The uploaded trade journal is unavailable; upload it again.",
        ),
    ],
)
def test_known_user_input_canonical_message_is_strictly_idempotent(
    error_code: str,
    raw: str,
    expected: str,
) -> None:
    reference = "TASK-ERR-0123456789ABCDEF0123456789ABCDEF"
    canonical = task_error_service.sanitize_task_error_summary(
        error_code,
        raw,
        reference_id=reference,
    )

    assert canonical == f"{expected} Reference: {reference}"
    assert task_error_service.sanitize_task_error_summary(
        error_code,
        expected,
        reference_id=reference,
    ) == canonical
    assert task_error_service.sanitize_task_error_summary(error_code, canonical) == canonical

    tampered = f"{canonical} attacker-controlled suffix"
    rejected = task_error_service.sanitize_task_error_summary(error_code, tampered)
    assert rejected.startswith("Task failed unexpectedly. Reference: TASK-ERR-")
    assert expected not in rejected and "attacker-controlled" not in rejected


@pytest.mark.parametrize("writer_name", ["mark_task_failed", "mark_task_retry_queued"])
@pytest.mark.parametrize(
    ("exception_type", "raw", "expected", "forbidden"),
    [
        (
            ValueError,
            "invalid date: 2026-99-91",
            "The task contains an invalid date.",
            "2026-99-91",
        ),
        (
            FileNotFoundError,
            "trade journal file not found: /Users/alice/private.csv",
            "The uploaded trade journal is unavailable; upload it again.",
            "/Users/alice/private.csv",
        ),
    ],
)
def test_captured_known_input_survives_real_task_run_sanitizer(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    writer_name: str,
    exception_type: type[Exception],
    raw: str,
    expected: str,
    forbidden: str,
) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch(_sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(params)
        return {"id": params["task_id"], "status": params["status"], "payload": {}}

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_fetch)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda _row: None)
    logger = logging.getLogger(f"{__name__}.{writer_name}.{exception_type.__name__}")
    caplog.set_level(logging.ERROR, logger=logger.name)

    try:
        raise exception_type(raw)
    except Exception as exc:
        captured_summary = task_error_service.capture_task_exception(
            logger,
            exc,
            task_id=67,
            task_type="unit.known_input",
            phase="execution",
        )

    writer = getattr(task_run_service, writer_name)
    writer(
        67,
        error_code=exception_type.__name__,
        error_summary=captured_summary,
        execution_token="unit-token",
    )

    persisted_summary = captured["error_summary"]
    captured_reference = _REFERENCE_RE.search(captured_summary)
    persisted_reference = _REFERENCE_RE.search(persisted_summary)
    assert captured_summary == persisted_summary
    assert persisted_summary.startswith(f"{expected} Reference: TASK-ERR-")
    assert captured_reference is not None and persisted_reference is not None
    assert captured_reference.group(0) == persisted_reference.group(0)
    assert captured_reference.group(0) in caplog.text
    assert raw in caplog.text
    assert raw not in persisted_summary and forbidden not in persisted_summary


@pytest.mark.parametrize("writer_name", ["mark_task_failed", "mark_task_retry_queued"])
def test_task_run_persistence_boundary_sanitizes_direct_dangerous_call(
    monkeypatch: pytest.MonkeyPatch,
    writer_name: str,
) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(sql=sql, params=params)
        return {"id": params["task_id"], "status": params["status"], "payload": {}}

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_fetch)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda _row: None)
    writer = getattr(task_run_service, writer_name)
    writer(
        71,
        error_code="RuntimeError",
        error_summary=(
            'Traceback (most recent call last):\n  File "/Users/alice/worker.py", line 4\n'
            "postgresql://admin:pw@db/prod secret=hidden"
        ),
        execution_token="unit-token",
    )

    public = captured["params"]["error_summary"]
    assert _REFERENCE_RE.search(public)
    assert "Traceback" not in public
    assert "/Users" not in public
    assert "postgresql://" not in public
    assert "secret" not in public


def _patch_failed_runner(
    monkeypatch: pytest.MonkeyPatch,
    *,
    exception: Exception,
    retry_record: dict[str, Any] | None = None,
) -> tuple[Any, dict[str, Any]]:
    from src.workers import tasks

    task = {"id": 81, "task_type": "unit.error", "payload": {}, "timeout_seconds": 30}
    captured: dict[str, Any] = {}
    monkeypatch.setattr(tasks, "get_task_run", lambda _task_id: task)
    monkeypatch.setattr(tasks, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(
        tasks,
        "mark_task_running",
        lambda _task_id, stage: {**task, "status": "running", "deadline_at": None},
    )

    def failing_handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
        raise exception

    monkeypatch.setattr(tasks, "get_task_handler", lambda _task_type: failing_handler)

    def fake_retry(_task_id: int, **kwargs: Any) -> dict[str, Any] | None:
        captured["retry"] = kwargs
        if retry_record is None:
            return None
        return {**retry_record, **kwargs}

    def fake_failed(_task_id: int, **kwargs: Any) -> dict[str, Any]:
        captured["failed"] = kwargs
        return {"status": "failed", **kwargs}

    monkeypatch.setattr(tasks, "mark_task_retry_queued", fake_retry)
    monkeypatch.setattr(tasks, "mark_task_failed", fake_failed)
    monkeypatch.setattr(tasks, "mark_task_succeeded", lambda *_args, **_kwargs: pytest.fail("unexpected success"))
    return tasks, captured


@pytest.mark.parametrize(
    "exception",
    [
        RuntimeError("runtime raw /Users/alice/private.csv token=hidden"),
        ValueError("value raw C:\\private\\secret.csv"),
    ],
)
def test_worker_unknown_error_logs_full_exception_under_public_reference(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exception: Exception,
) -> None:
    tasks, _captured = _patch_failed_runner(monkeypatch, exception=exception)
    caplog.set_level(logging.ERROR, logger=tasks.__name__)

    result = tasks.run_task_inline(81)

    public = result["error_summary"]
    reference = _REFERENCE_RE.search(public)
    assert reference is not None
    assert str(exception) not in public
    assert reference.group(0) in caplog.text
    assert str(exception) in caplog.text
    assert "task_id=81" in caplog.text
    assert "task_type=unit.error" in caplog.text
    assert "phase=execution" in caplog.text


def test_worker_retry_reuses_sanitized_reference_and_keeps_error_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tasks, captured = _patch_failed_runner(
        monkeypatch,
        exception=RuntimeError("retry raw secret=hidden"),
        retry_record={"status": "queued", "retry_delay_seconds": 7},
    )
    dispatched: dict[str, int] = {}
    monkeypatch.setattr(
        "src.infrastructure.task_queue.enqueue_task_run",
        lambda task_id, delay_ms=0: dispatched.update(task_id=task_id, delay_ms=delay_ms),
    )

    result = tasks.run_task_inline(81)

    public = captured["retry"]["error_summary"]
    assert result["status"] == "queued"
    assert result["error_code"] == "RuntimeError"
    assert result["error_summary"] == public
    assert _REFERENCE_RE.search(public)
    assert "retry raw" not in public and "secret" not in public
    assert dispatched == {"task_id": 81, "delay_ms": 7000}


def test_retry_dispatch_failure_gets_new_logged_reference(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    tasks, captured = _patch_failed_runner(
        monkeypatch,
        exception=RuntimeError("primary failure token=first"),
        retry_record={"status": "queued", "retry_delay_seconds": 3},
    )
    dispatch_raw = r"redis://:pw@cache/private C:\secret.txt token=second"
    monkeypatch.setattr(
        "src.infrastructure.task_queue.enqueue_task_run",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError(dispatch_raw)),
    )
    caplog.set_level(logging.ERROR, logger=tasks.__name__)

    result = tasks.run_task_inline(81)

    public = captured["failed"]["error_summary"]
    reference = _REFERENCE_RE.search(public)
    assert result["status"] == "failed"
    assert result["error_code"] == "RETRY_DISPATCH_FAILED"
    assert public.startswith("Task retry dispatch failed. Reference: TASK-ERR-")
    assert reference is not None and reference.group(0) in caplog.text
    assert dispatch_raw in caplog.text
    assert dispatch_raw not in public
    assert "phase=retry_dispatch" in caplog.text


def test_known_system_errors_are_fixed_and_keep_result_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch(_sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(params)
        return {"id": params["task_id"], "status": params["status"], "payload": {}}

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_fetch)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda _row: None)
    result_payload = {"stage": "runner.start", "deadline_at": "2026-07-18T10:00:00Z"}
    task_run_service.mark_task_failed(
        91,
        error_code="TASK_DEADLINE_EXCEEDED",
        error_summary="task 91 deadline exceeded at runner.start",
        result=result_payload,
    )

    assert captured["error_code"] == "TASK_DEADLINE_EXCEEDED"
    assert captured["error_summary"] == "Task exceeded its execution deadline."
    assert "runner.start" in captured["result"]


def test_success_and_prestart_cancellation_do_not_enter_error_capture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.workers import tasks

    task = {"id": 101, "task_type": "unit.ok", "payload": {}, "timeout_seconds": None}
    monkeypatch.setattr(tasks, "get_task_run", lambda _task_id: task)
    monkeypatch.setattr(
        tasks,
        "capture_task_exception",
        lambda *_args, **_kwargs: pytest.fail("success/cancel entered error capture"),
    )

    monkeypatch.setattr(tasks, "is_task_cancellation_requested", lambda _task_id: True)
    monkeypatch.setattr(
        tasks,
        "mark_task_cancelled",
        lambda _task_id, result: {"status": "cancelled", "result": result},
    )
    cancelled = tasks.run_task_inline(101)
    assert cancelled == {"status": "cancelled", "result": {"reason": "cancelled before start"}}

    monkeypatch.setattr(tasks, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(
        tasks,
        "mark_task_running",
        lambda _task_id, stage: {**task, "status": "running", "deadline_at": None},
    )
    monkeypatch.setattr(tasks, "get_task_handler", lambda _task_type: lambda *_args: {"ok": True})
    monkeypatch.setattr(
        tasks,
        "mark_task_succeeded",
        lambda _task_id, result: {"status": "succeeded", "result": result, "error_summary": None},
    )
    succeeded = tasks.run_task_inline(101)
    assert succeeded == {"status": "succeeded", "result": {"ok": True}, "error_summary": None}
