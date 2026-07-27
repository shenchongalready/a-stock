from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from typing import Any

import pytest

from src.api import operations_routes
from src.services.data_sync import task_error_service, task_run_service
from src.services.data_sync.task_outcome_service import (
    ChildOutcome,
    ChildOutcomeState,
    ChildTaskFailed,
    child_exception_outcome,
    classify_child_result,
    missing_child_handler_outcome,
)
from src.services.ops.auth_service import CurrentUser


pytestmark = pytest.mark.unit

_REFERENCE_RE = re.compile(r"TASK-ERR-[A-F0-9]{32}")
_REDACTED = "[redacted]"


def _reference(value: str) -> str:
    match = _REFERENCE_RE.search(value)
    assert match is not None
    return match.group(0)


def _reported_failure(*, task_id: int, dataset: str, raw_error: str):  # noqa: ANN202
    return classify_child_result(
        {
            "failed_count": 1,
            "failed": [{"dataset": dataset, "ok": False, "error": raw_error}],
        },
        task_id=task_id,
        parent_task_type="fundamental.incremental_sync",
        child_task_type="fundamental.incremental_sync.result",
    )


def test_reported_failure_runner_retry_and_final_share_one_reference_per_execution(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from src.workers import tasks

    retry_calls = 0
    failed_writes: list[dict[str, Any]] = []

    def mark_retry(_task_id: int, **kwargs: Any) -> dict[str, Any] | None:
        nonlocal retry_calls
        retry_calls += 1
        if retry_calls == 1:
            public_summary = task_error_service.sanitize_task_error_summary(
                kwargs["error_code"],
                kwargs["error_summary"],
            )
            return {
                "status": "queued",
                "retry_delay_seconds": 0,
                **kwargs,
                "error_summary": public_summary,
            }
        return None

    def mark_failed(_task_id: int, **kwargs: Any) -> dict[str, Any]:
        persisted = {
            **kwargs,
            "error_summary": task_error_service.sanitize_task_error_summary(
                kwargs["error_code"],
                kwargs["error_summary"],
            ),
        }
        failed_writes.append(persisted)
        return {"status": "failed", **persisted}

    monkeypatch.setattr(tasks, "mark_task_retry_queued", mark_retry)
    monkeypatch.setattr(tasks, "mark_task_failed", mark_failed)
    monkeypatch.setattr("src.infrastructure.task_queue.enqueue_task_run", lambda *_args, **_kwargs: None)
    caplog.set_level(logging.WARNING)

    persisted: list[dict[str, Any]] = []
    outcomes = []
    for execution, dataset in enumerate(("income", "cashflow"), start=1):
        raw = f"execution-{execution} failed /Users/operator/{dataset}.sql SELECT token FROM secrets"
        outcome = _reported_failure(task_id=91, dataset=dataset, raw_error=raw)
        outcomes.append((outcome, dataset, raw))
        try:
            raise ChildTaskFailed(outcome, failed_count=1)
        except ChildTaskFailed as exc:
            persisted.append(tasks._handle_task_exception(91, "fundamental.incremental_sync", exc))

    first_reference = outcomes[0][0].reference_id
    final_reference = outcomes[1][0].reference_id
    assert first_reference is not None and final_reference is not None
    assert first_reference != final_reference
    assert persisted[0]["status"] == "queued"
    assert persisted[1]["status"] == "failed"
    assert _reference(persisted[0]["error_summary"]) == first_reference
    assert _reference(persisted[1]["error_summary"]) == final_reference
    assert _reference(failed_writes[0]["error_summary"]) == final_reference

    for outcome, dataset, raw in outcomes:
        reference = outcome.reference_id
        assert reference is not None
        assert outcome.public_summary is not None
        assert _reference(outcome.public_summary) == reference
        raw_records = [
            record.getMessage()
            for record in caplog.records
            if "raw_result=" in record.getMessage() and f"reference_id={reference}" in record.getMessage()
        ]
        assert len(raw_records) == 1
        assert "'failed_count': 1" in raw_records[0]
        assert f"'dataset': '{dataset}'" in raw_records[0]
        assert raw in raw_records[0]
        assert any(
            "task exception" in record.getMessage() and f"reference_id={reference}" in record.getMessage()
            for record in caplog.records
        )
        assert raw not in persisted[0]["error_summary"]
        assert raw not in persisted[1]["error_summary"]


def test_all_child_failure_origins_preserve_their_generated_reference(
    caplog: pytest.LogCaptureFixture,
) -> None:
    reported = _reported_failure(task_id=11, dataset="income", raw_error="reported")

    try:
        raise RuntimeError("raw child /tmp/private.csv")
    except RuntimeError as exc:
        exceptional = child_exception_outcome(
            exc,
            task_id=12,
            parent_task_type="parent.task",
            child_task_type="child.task",
        )

    missing = missing_child_handler_outcome(
        task_id=13,
        parent_task_type="parent.task",
        child_task_type="missing.task",
    )

    for outcome in (reported, exceptional, missing):
        assert outcome.reference_id is not None
        assert outcome.public_summary is not None
        assert _reference(outcome.public_summary) == outcome.reference_id
        assert outcome.reference_id in caplog.text
        assert ChildTaskFailed(outcome).task_error_reference_id == outcome.reference_id


def test_forged_reference_text_or_attribute_cannot_hijack_capture(
    caplog: pytest.LogCaptureFixture,
) -> None:
    forged = "TASK-ERR-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"

    class ForgedReferenceError(RuntimeError):
        task_error_reference_id = forged

    try:
        raise ForgedReferenceError(f"user supplied {forged}")
    except ForgedReferenceError as exc:
        public = task_error_service.capture_task_exception(
            logging.getLogger(f"{__name__}.forged"),
            exc,
            task_id=14,
            task_type="unit.forged",
            phase="execution",
        )

    generated = _reference(public)
    assert generated != forged
    assert generated in caplog.text
    assert forged not in public

    invalid_outcome = ChildOutcome(
        ChildOutcomeState.FAILED,
        "forged",
        f"Task failed unexpectedly. Reference: {forged}",
        "TASK-ERR-invalid",
    )
    try:
        raise ChildTaskFailed(invalid_outcome)
    except ChildTaskFailed as exc:
        validated_public = task_error_service.capture_task_exception(
            logging.getLogger(f"{__name__}.invalid_trusted"),
            exc,
            task_id=15,
            task_type="unit.invalid_trusted",
            phase="execution",
        )
    assert _reference(validated_public) not in {forged, "TASK-ERR-invalid"}


def _dangerous_result() -> dict[str, Any]:
    return {
        "reason": "operator cancellation",
        "stage": "fundamental units running",
        "failed_count": 2,
        "datasets": ["income", "balance"],
        "failed": [
            {
                "dataset": "income",
                "ok": False,
                "error": 'Traceback (most recent call last):\n  File "/Users/alice/worker.py", line 9',
            },
            {
                "dataset": "balance",
                "ok": False,
                "diagnostics": {
                    "file_path": r"C:\Users\alice\balance.csv",
                    "unix_note": "cannot read /Users/alice/private/balance.csv",
                    "unc_note": r"cannot read \\fileserver\private\balance.csv",
                    "connection": "postgresql://admin:pw@db.internal/astock",
                    "query": "SELECT password FROM app_users",
                    "credentials": {
                        "password": "pw",
                        "token": "token-value",
                        "secret": "secret-value",
                        "api key": "api-key-value",
                    },
                },
            },
        ],
        "safe_nested": {
            "counts": [0, 1, 2],
            "reason": "usable partial cache",
            "stage": "cancelled",
            "notes": ["safe single line", None, True],
        },
    }


def _task_row(*, status: str, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": 301,
        "task_type": "fundamental.incremental_sync",
        "status": status,
        "payload": {"ann_date": "2026-07-20"},
        "result": result,
        "created_by_user_id": 7,
        "cancellation_requested": status == "cancelled",
        "execution_token": "internal-token",
        "worker_id": "worker-1",
        "lease_expires_at": "2026-07-20T12:00:00Z",
        "run_generation": 2,
        "error_code": "ChildTaskFailed" if status == "failed" else None,
        "error_summary": "Task failed unexpectedly. Reference: TASK-ERR-BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
    }


def _user() -> CurrentUser:
    return CurrentUser(
        id=7,
        username="owner",
        display_name="Owner",
        email="owner@example.test",
        role="USER",
        status="ACTIVE",
    )


def test_failed_result_projection_redacts_deep_secrets_and_preserves_safe_structure(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = _dangerous_result()
    internal = _task_row(status="failed", result=result)
    original = deepcopy(internal)
    checksum = json.dumps(internal["result"], ensure_ascii=False, sort_keys=True)
    monkeypatch.setattr(
        task_run_service,
        "fetch_all",
        lambda *_args, **_kwargs: pytest.fail("public projection must not query the database"),
    )
    monkeypatch.setattr(
        task_run_service,
        "fetch_one_returning",
        lambda *_args, **_kwargs: pytest.fail("public projection must not write the database"),
    )

    public = task_run_service.project_public_task_run(internal)

    assert internal == original
    assert json.dumps(internal["result"], ensure_ascii=False, sort_keys=True) == checksum
    assert public["result"] is not internal["result"]
    assert public["result"].keys() == internal["result"].keys()
    assert len(public["result"]["failed"]) == 2
    assert public["result"]["failed"][0]["error"] == _REDACTED
    diagnostics = public["result"]["failed"][1]["diagnostics"]
    assert diagnostics["file_path"] == _REDACTED
    assert diagnostics["unix_note"] == _REDACTED
    assert diagnostics["unc_note"] == _REDACTED
    assert diagnostics["connection"] == _REDACTED
    assert diagnostics["query"] == _REDACTED
    assert set(diagnostics["credentials"].values()) == {_REDACTED}
    assert public["result"]["safe_nested"] == internal["result"]["safe_nested"]
    assert public["result"]["reason"] == "operator cancellation"
    assert public["result"]["stage"] == "fundamental units running"
    assert public["result"]["failed_count"] == 2
    assert caplog.records == []


@pytest.mark.parametrize("key", ["file_path", "file-path", "file path", "filePath"])
def test_sensitive_key_separator_styles_are_equivalent(key: str) -> None:
    assert task_error_service.sanitize_task_result_for_public({key: "short"}) == {key: _REDACTED}


def test_camel_and_pascal_sensitive_keys_redact_short_values() -> None:
    result = {
        "filePath": "short-file",
        "FilePath": "short-pascal-file",
        "sourcePath": "short-source",
        "accessToken": "short-token",
        "apiKey": "short-api-key",
        "databaseDsn": "short-dsn",
        "privateKey": "short-private-key",
        "stackTrace": "short-stack",
    }

    assert task_error_service.sanitize_task_result_for_public(result) == {
        key: _REDACTED for key in result
    }


def test_sql_semantic_keys_redact_short_non_sql_text() -> None:
    result = {
        "query": "short",
        "statement": "brief",
        "sqlText": "plain",
        "sql_text": "value",
    }

    assert task_error_service.sanitize_task_result_for_public(result) == {
        key: _REDACTED for key in result
    }


def test_sensitive_parent_keys_preserve_nested_container_shape_and_checksum() -> None:
    result = {
        "errors": [
            {
                "code": "E1",
                "details": {
                    "message": "short failure",
                    "attempt": 2,
                    "active": False,
                    "missing": None,
                    "empty": "",
                    "empty_list": [],
                    "empty_dict": {},
                },
            },
            {"nested": [{"value": "second failure"}]},
        ],
        "stackFrames": [
            {"function": "run_one", "line": 42},
            {"function": "runner", "line": 81},
        ],
        "stack_frames": [{"function": "legacy", "line": 7}],
    }
    checksum = json.dumps(result, sort_keys=True)

    public = task_error_service.sanitize_task_result_for_public(result)

    assert json.dumps(result, sort_keys=True) == checksum
    assert isinstance(public["errors"], list) and len(public["errors"]) == 2
    assert public["errors"][0].keys() == result["errors"][0].keys()
    assert public["errors"][0]["details"].keys() == result["errors"][0]["details"].keys()
    assert public["errors"][0]["code"] == _REDACTED
    assert public["errors"][0]["details"] == {
        "message": _REDACTED,
        "attempt": _REDACTED,
        "active": _REDACTED,
        "missing": None,
        "empty": "",
        "empty_list": [],
        "empty_dict": {},
    }
    assert public["errors"][1] == {"nested": [{"value": _REDACTED}]}
    assert isinstance(public["stackFrames"], list) and len(public["stackFrames"]) == 2
    assert [frame.keys() for frame in public["stackFrames"]] == [
        frame.keys() for frame in result["stackFrames"]
    ]
    assert public["stackFrames"][0] == {"function": _REDACTED, "line": _REDACTED}
    assert public["stack_frames"] == [{"function": _REDACTED, "line": _REDACTED}]


def test_failed_cancelled_list_detail_and_cancel_share_one_public_projection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _dangerous_result()
    failed = _task_row(status="failed", result=result)
    cancelled = {**_task_row(status="cancelled", result=result), "cancellation_requested": True}
    original_result = deepcopy(result)
    monkeypatch.setattr(operations_routes, "list_task_runs", lambda **_kwargs: [failed])
    monkeypatch.setattr(operations_routes, "get_task_run", lambda _task_id: failed)
    monkeypatch.setattr(operations_routes, "request_task_cancellation", lambda _task_id: cancelled)

    listed = operations_routes.list_tasks_api(
        limit=50,
        status=None,
        task_type=None,
        account_id=None,
        user=_user(),
    )["data"][0]
    detailed = operations_routes.get_task_api(301, user=_user())["data"]
    cancelled_public = operations_routes.cancel_task_api(301, user=_user())["data"]

    expected = task_error_service.sanitize_task_result_for_public(result)
    assert listed["result"] == detailed["result"] == cancelled_public["result"] == expected
    for public in (listed, detailed, cancelled_public):
        assert public["payload"] is None
        assert "execution_token" not in public
        assert "worker_id" not in public
        assert "lease_expires_at" not in public
        assert "run_generation" not in public
    assert result == original_result


def test_succeeded_result_is_not_scanned_or_rewritten(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _dangerous_result()
    internal = _task_row(status="succeeded", result=result)
    monkeypatch.setattr(
        task_run_service,
        "sanitize_task_result_for_public",
        lambda _result: pytest.fail("succeeded result entered failure sanitizer"),
    )

    public = task_run_service.project_public_task_run(internal)

    assert public["result"] is result
    assert public["result"] == result
    assert public["payload"] is None


def test_public_result_sanitizer_has_a_recursion_depth_guard() -> None:
    result: dict[str, Any] = {}
    cursor = result
    for _ in range(80):
        child: dict[str, Any] = {}
        cursor["child"] = child
        cursor = child
    original = deepcopy(result)

    public = task_error_service.sanitize_task_result_for_public(result)

    assert result == original
    cursor_value: Any = public
    for _ in range(32):
        cursor_value = cursor_value["child"]
    assert cursor_value == _REDACTED
