"""K-33 HONEST-STATE: notification outcomes and required PDF archiving."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any

import pytest

from src.api import operations_routes
from src.domain.schemas import NotificationSendReportRequest
from src.infrastructure.task_execution_context import (
    TaskCancellationRequested,
    TaskDeadlineExceeded,
    TaskLeaseLost,
)
from src.services.alert_rule import evaluation
from src.services.ops import notification_service
from src.services.providers import eastmoney_research_service as research
from src.services.task_handler_parts import events
from src.workers import tasks as worker_tasks


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("results", "expected"),
    [
        ([], "SKIPPED"),
        ([{"ok": True}, {"ok": True}], "SENT"),
        ([{"ok": True}, {"ok": False}], "PARTIAL"),
        ([{"ok": False}, {"ok": False}], "FAILED"),
        ([{"ok": 0}, {"ok": None}], "FAILED"),
    ],
)
def test_notification_delivery_status_four_terminal_states(
    results: list[dict[str, Any]],
    expected: str,
) -> None:
    assert notification_service.notification_delivery_status(results) == expected


def _evaluate_alert(
    monkeypatch: pytest.MonkeyPatch,
    *,
    results: list[dict[str, Any]] | None = None,
    notify_error: Exception | None = None,
    notify_channels: str | None = None,
) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]], int]:
    writes: list[tuple[str, dict[str, Any]]] = []
    notify_calls = 0

    monkeypatch.setattr(evaluation, "_expire_active_rules", lambda **kwargs: 0)
    monkeypatch.setattr(evaluation, "_validate_active_rule", lambda *args, **kwargs: None)
    monkeypatch.setattr(evaluation, "_latest_price", lambda ts_code: {"price": "10.00"})
    monkeypatch.setattr(
        evaluation,
        "_evaluate_rule_condition",
        lambda *args, **kwargs: {
            "hit": True,
            "threshold": 9,
            "distance": 0,
            "evidence": {"metric": "fixture"},
        },
    )
    monkeypatch.setattr(
        evaluation,
        "_persist_alert_trigger_transaction",
        lambda *args, **kwargs: (
            {"id": 31, "notify_status": "SKIPPED"},
            {"id": 41},
        ),
    )

    def fake_execute(sql: str, params: dict[str, Any]) -> int:
        writes.append((sql, dict(params)))
        return 1

    def fake_notify(**kwargs: Any) -> list[dict[str, Any]]:
        nonlocal notify_calls
        notify_calls += 1
        if notify_error is not None:
            raise notify_error
        return list(results or [])

    monkeypatch.setattr(evaluation, "execute", fake_execute)
    monkeypatch.setattr(evaluation, "notify", fake_notify)
    result = evaluation.evaluate_alert_rule(
        {
            "id": 11,
            "user_id": 7,
            "family_id": 7,
            "account_id": 3,
            "ts_code": "600519.SH",
            "stock_name": "贵州茅台",
            "rule_type": "PRICE_REACH_BUY",
            "status": "ACTIVE",
            "notify_channels": notify_channels,
        },
        now=datetime(2026, 7, 21, 10, 0),
    )
    return result, writes, notify_calls


@pytest.mark.parametrize(
    ("results", "expected"),
    [
        ([{"ok": True}, {"ok": True}], "SENT"),
        ([{"ok": True}, {"ok": False}], "PARTIAL"),
        ([{"ok": False}, {"ok": 0}], "FAILED"),
    ],
)
def test_alert_trigger_persists_and_returns_honest_notify_status(
    monkeypatch: pytest.MonkeyPatch,
    results: list[dict[str, Any]],
    expected: str,
) -> None:
    result, writes, notify_calls = _evaluate_alert(
        monkeypatch,
        results=results,
        notify_channels="email,wecom",
    )

    assert notify_calls == 1
    assert result["notify_status"] == expected
    assert result["trigger"]["notify_status"] == expected
    assert writes[-1][1] == {"notify_status": expected, "trigger_id": 31}


def test_alert_trigger_skip_and_notification_exception_states(monkeypatch: pytest.MonkeyPatch) -> None:
    skipped, writes, notify_calls = _evaluate_alert(monkeypatch, notify_channels=None)
    assert notify_calls == 0
    assert skipped["notify_status"] == skipped["trigger"]["notify_status"] == "SKIPPED"
    assert writes[-1][1]["notify_status"] == "SKIPPED"

    failed, writes, notify_calls = _evaluate_alert(
        monkeypatch,
        notify_error=RuntimeError("provider unavailable"),
        notify_channels="email",
    )
    assert notify_calls == 1
    assert failed["notify_status"] == failed["trigger"]["notify_status"] == "FAILED"
    assert writes[-1][1]["notify_status"] == "FAILED"


@pytest.mark.parametrize(
    ("results", "expected_marks"),
    [
        ([], []),
        ([{"channel": "email", "ok": False}], []),
        ([{"channel": "email", "ok": True}, {"channel": "wecom", "ok": False}], []),
        ([{"channel": "email", "ok": True}, {"channel": "wecom", "ok": True}], [(7, 19, "SENT")]),
    ],
)
def test_report_status_changes_only_when_every_channel_succeeds(
    monkeypatch: pytest.MonkeyPatch,
    results: list[dict[str, Any]],
    expected_marks: list[tuple[int, int, str]],
) -> None:
    report = {"id": 19, "user_id": 7, "status": "READY"}
    delivery = {
        "report_id": 19,
        "any_ok": any(item.get("ok") is True for item in results),
        "results": results,
    }
    marks: list[tuple[int, int, str]] = []
    monkeypatch.setattr(operations_routes, "get_user_report", lambda user_id, report_id: dict(report))
    monkeypatch.setattr(operations_routes, "send_report_document", lambda **kwargs: delivery)
    monkeypatch.setattr(
        operations_routes,
        "mark_user_report_status",
        lambda user_id, report_id, status: marks.append((user_id, report_id, status)),
    )

    response = operations_routes.send_report_notification_api(
        NotificationSendReportRequest(report_id=19, channels=["email", "wecom"]),
        user=SimpleNamespace(id=7),
    )

    assert response == {"success": True, "message": "report dispatched", "data": delivery}
    assert marks == expected_marks
    assert report["status"] == "READY"


class _Notifier(notification_service.BaseNotifier):
    def __init__(self, name: str, *, enabled: bool = True, succeeds: bool = True) -> None:
        self.name = name
        self._enabled = enabled
        self._succeeds = succeeds

    def enabled(self) -> bool:
        return self._enabled

    def send(self, **kwargs: Any) -> dict[str, Any]:
        if not self._succeeds:
            raise notification_service.NotifierError("send failed")
        return {"channel": self.name, "ok": True, "target": f"target:{self.name}"}


def test_channel_audit_statuses_keep_their_existing_truth(monkeypatch: pytest.MonkeyPatch) -> None:
    logs: list[str] = []
    monkeypatch.setattr(
        notification_service,
        "_NOTIFIERS",
        {
            "ok": _Notifier("ok"),
            "failed": _Notifier("failed", succeeds=False),
            "disabled": _Notifier("disabled", enabled=False),
        },
    )
    monkeypatch.setattr(notification_service.settings, "notify_max_retries", 0)
    monkeypatch.setattr(
        notification_service,
        "_record_notification_log",
        lambda **kwargs: logs.append(kwargs["status"]) or {"id": len(logs)},
    )

    results = notification_service.notify(
        title="fixture",
        content="fixture",
        channels=["ok", "failed", "disabled", "unknown"],
    )

    assert logs == ["OK", "FAILED", "DISABLED", "UNKNOWN_CHANNEL"]
    assert notification_service.notification_delivery_status(results) == "PARTIAL"


@pytest.mark.parametrize("cached", [False, True], ids=["new-download", "cached-file"])
def test_required_pdf_archive_succeeds_for_new_and_cached_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    cached: bool,
) -> None:
    info_code = "K33-CACHED" if cached else "K33-NEW"
    pdf_path = tmp_path / f"{info_code}.pdf"
    if cached:
        pdf_path.write_bytes(b"%PDF" + b"x" * 2048)
    downloads = 0
    stored: list[tuple[str, dict[str, Any]]] = []

    def fake_download(_url: str, destination: str | Path, **kwargs: Any) -> None:
        nonlocal downloads
        downloads += 1
        Path(destination).write_bytes(b"%PDF" + b"new")

    monkeypatch.setattr(research, "eastmoney_download_file", fake_download)
    monkeypatch.setattr(
        research,
        "load_pdf_resource_singleflight",
        lambda _provider, _identity, _stage, producer: producer(),
    )
    monkeypatch.setattr(
        research,
        "store_file",
        lambda path, **kwargs: stored.append((str(path), dict(kwargs))) or {"id": 51},
    )

    saved_path = research.download_research_pdf(
        info_code,
        dest_dir=tmp_path,
        require_archive=True,
    )

    assert Path(saved_path) == pdf_path
    assert downloads == (0 if cached else 1)
    assert len(stored) == 1
    assert stored[0][1]["object_type"] == "research_pdf"
    assert stored[0][1]["metadata"].get("cached") is (True if cached else None)


@pytest.mark.parametrize("cached", [False, True], ids=["new-download", "cached-file"])
def test_required_pdf_archive_failure_propagates_but_sync_path_remains_compatible(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    cached: bool,
) -> None:
    info_code = "K33-CACHED-FAIL" if cached else "K33-NEW-FAIL"
    pdf_path = tmp_path / f"{info_code}.pdf"
    if cached:
        pdf_path.write_bytes(b"%PDF" + b"x" * 2048)
    monkeypatch.setattr(
        research,
        "eastmoney_download_file",
        lambda _url, destination, **_kwargs: Path(destination).write_bytes(b"%PDF" + b"new"),
    )
    monkeypatch.setattr(
        research,
        "load_pdf_resource_singleflight",
        lambda _provider, _identity, _stage, producer: producer(),
    )

    def fail_archive(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("object archive failed")

    monkeypatch.setattr(research, "store_file", fail_archive)

    with pytest.raises(RuntimeError, match="object archive failed"):
        research.download_research_pdf(info_code, dest_dir=tmp_path, require_archive=True)

    assert Path(research.download_research_pdf(info_code, dest_dir=tmp_path)) == pdf_path


def test_async_pdf_handler_requires_archive_and_propagates_processing_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(events, "is_task_cancellation_requested", lambda task_id: False)
    monkeypatch.setattr(events, "_task_progress_callback", lambda task_id: lambda *args: None)

    def successful_analysis(info_code: str, **kwargs: Any) -> dict[str, Any]:
        captured.update({"info_code": info_code, **kwargs})
        return {"insights": {}}

    monkeypatch.setattr(events, "analyze_research_pdf", successful_analysis)
    assert events._research_pdf_analysis_task(91, {"info_code": "K33"}) == {"insights": {}}
    assert captured["require_archive"] is True

    for message in ("archive failed /Users/private.pdf", "parser failed SELECT secret FROM object_assets"):
        error = RuntimeError(message)
        monkeypatch.setattr(events, "analyze_research_pdf", lambda *args, _error=error, **kwargs: (_ for _ in ()).throw(_error))
        with pytest.raises(RuntimeError) as caught:
            events._research_pdf_analysis_task(91, {"info_code": "K33"})
        assert caught.value is error


def test_async_pdf_handler_preserves_cancellation_deadline_and_lease_control_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(events, "is_task_cancellation_requested", lambda task_id: False)
    monkeypatch.setattr(events, "_task_progress_callback", lambda task_id: lambda *args: None)
    now = datetime(2026, 7, 21, tzinfo=timezone.utc)
    errors = [
        TaskCancellationRequested(task_id=91, stage="pdf"),
        TaskDeadlineExceeded(task_id=91, stage="pdf", deadline_at=now, cutoff_at=now, observed_at=now),
        TaskLeaseLost(task_id=91, stage="pdf"),
    ]
    for error in errors:
        monkeypatch.setattr(events, "analyze_research_pdf", lambda *args, _error=error, **kwargs: (_ for _ in ()).throw(_error))
        with pytest.raises(type(error)) as caught:
            events._research_pdf_analysis_task(91, {"info_code": "K33"})
        assert caught.value is error

    cancelled_writes: list[dict[str, Any]] = []
    monkeypatch.setattr(events, "analyze_research_pdf", lambda *args, **kwargs: {"cancelled": True})
    monkeypatch.setattr(events, "mark_task_cancelled", lambda task_id, result: cancelled_writes.append(result))
    assert events._research_pdf_analysis_task(91, {"info_code": "K33"})["cancelled"] is True
    assert cancelled_writes == [{"cancelled": True}]


def test_archive_failure_retries_then_fails_without_public_raw_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_error = "archive failed /Users/private/report.pdf SELECT token FROM secrets"
    public_summary = "Task failed unexpectedly. Reference: TASK-ERR-0123456789ABCDEF0123456789ABCDEF"
    retries: list[dict[str, Any] | None] = [
        {"id": 91, "status": "queued", "retry_delay_seconds": 0},
        None,
    ]
    retry_writes: list[dict[str, Any]] = []
    failed_writes: list[dict[str, Any]] = []
    dispatches: list[int] = []
    monkeypatch.setattr(worker_tasks, "capture_task_exception", lambda *args, **kwargs: public_summary)
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_retry_queued",
        lambda task_id, **kwargs: retry_writes.append(dict(kwargs)) or retries.pop(0),
    )
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_failed",
        lambda task_id, **kwargs: failed_writes.append(dict(kwargs)) or {"id": task_id, "status": "failed"},
    )
    monkeypatch.setattr("src.infrastructure.task_queue.enqueue_task_run", lambda task_id, **kwargs: dispatches.append(task_id))

    first = worker_tasks._handle_task_exception(91, "research.pdf_analysis", RuntimeError(raw_error))
    second = worker_tasks._handle_task_exception(91, "research.pdf_analysis", RuntimeError(raw_error))

    assert first["status"] == "queued"
    assert second["status"] == "failed"
    assert dispatches == [91]
    assert [write["error_summary"] for write in retry_writes] == [public_summary, public_summary]
    assert failed_writes[0]["error_summary"] == public_summary
    assert raw_error not in public_summary


def test_task_error_reference_correlates_public_summary_with_full_internal_log(caplog: pytest.LogCaptureFixture) -> None:
    raw_error = "object store DSN=postgresql://secret@localhost /Users/private/report.pdf"
    logger = logging.getLogger("tests.k33.honest_state")
    with caplog.at_level(logging.ERROR):
        try:
            raise RuntimeError(raw_error)
        except RuntimeError as exc:
            summary = worker_tasks.capture_task_exception(
                logger,
                exc,
                task_id=91,
                task_type="research.pdf_analysis",
                phase="execution",
            )

    reference = re.search(r"TASK-ERR-[A-F0-9]{32}", summary)
    assert reference is not None
    assert reference.group(0) in caplog.text
    assert raw_error in caplog.text
    assert raw_error not in summary
