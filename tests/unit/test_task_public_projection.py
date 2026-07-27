from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from fastapi import HTTPException

from src.api import operations_routes
from src.services.data_sync import task_run_creation_service, task_run_service
from src.services.ops.auth_service import CurrentUser


pytestmark = pytest.mark.unit


def _user(user_id: int, *, admin: bool = False) -> CurrentUser:
    return CurrentUser(
        id=user_id,
        username=f"user-{user_id}",
        display_name=f"User {user_id}",
        email=f"user-{user_id}@example.test",
        role="ADMIN" if admin else "USER",
        status="ACTIVE",
    )


def _task_row(task_id: int, *, owner_id: int = 7, status: str = "queued") -> dict[str, Any]:
    return {
        "id": task_id,
        "task_type": "trade-journal.analyze",
        "queue_name": "default",
        "status": status,
        "priority": 3,
        "idempotency_key": f"task-{task_id}",
        "payload": {
            "file_path": "/Users/alice/private/import.csv",
            "filter_expr": {
                "date": "2099-01-02",
                "nested": [
                    {"dsn": "postgresql://admin:pw@db.internal/astock"},
                    {"sql": "SELECT secret FROM credentials"},
                    {"secret": "token-value"},
                ],
            },
        },
        "result": {"checked": 2},
        "current_stage": "queued",
        "progress_current": 0,
        "progress_total": 2,
        "retry_count": 0,
        "max_retries": 1,
        "retry_delay_seconds": 30,
        "timeout_seconds": 60,
        "cancellation_requested": False,
        "created_by_user_id": owner_id,
        "account_id": 31,
        "scheduled_at": "2026-07-18T09:00:00+00:00",
        "started_at": None,
        "finished_at": None,
        "deadline_at": None,
        "last_heartbeat_at": None,
        "execution_token": "fenced-internal-token",
        "worker_id": "worker-alert",
        "lease_expires_at": "2026-07-18T09:01:30+00:00",
        "run_generation": 2,
        "created_at": "2026-07-18T09:00:00+00:00",
        "updated_at": "2026-07-18T09:00:00+00:00",
        "error_code": None,
        "error_summary": None,
    }


def _assert_public_projection(internal: dict[str, Any], public: dict[str, Any]) -> None:
    assert public is not internal
    internal_only = {"execution_token", "worker_id", "lease_expires_at", "run_generation"}
    assert public.keys() == internal.keys() - internal_only
    assert public["payload"] is None
    for key, value in internal.items():
        if key != "payload" and key not in internal_only:
            assert public[key] == value


def test_public_projection_copies_row_without_mutating_or_scanning_payload() -> None:
    internal = _task_row(1)
    original = deepcopy(internal)

    public = task_run_service.project_public_task_run(internal)

    _assert_public_projection(internal, public)
    assert internal == original
    serialized = repr(public)
    for forbidden in (
        "/Users/alice/private/import.csv",
        "postgresql://",
        "SELECT secret",
        "2099-01-02",
        "token-value",
    ):
        assert forbidden not in serialized


@pytest.mark.parametrize("viewer", [_user(7), _user(99, admin=True)])
def test_task_list_projects_every_row_without_cross_row_mutation(
    monkeypatch: pytest.MonkeyPatch,
    viewer: CurrentUser,
) -> None:
    internal_rows = [_task_row(11, owner_id=7), _task_row(12, owner_id=8, status="running")]
    internal_rows[1]["result"] = {"checked": 9}
    originals = deepcopy(internal_rows)
    captured: dict[str, Any] = {}

    def fake_list(**kwargs: Any) -> list[dict[str, Any]]:
        captured.update(kwargs)
        return internal_rows

    monkeypatch.setattr(operations_routes, "list_task_runs", fake_list)

    public_rows = operations_routes.list_tasks_api(
        limit=50,
        status=None,
        task_type=None,
        account_id=None,
        user=viewer,
    )["data"]

    assert len(public_rows) == 2
    for internal, public in zip(internal_rows, public_rows, strict=True):
        _assert_public_projection(internal, public)
    assert public_rows[0] is not public_rows[1]
    assert public_rows[0]["result"] == {"checked": 2}
    assert public_rows[1]["result"] == {"checked": 9}
    assert internal_rows == originals
    assert captured["created_by_user_id"] == (None if viewer.is_admin else viewer.id)
    assert captured["include_system"] is viewer.is_admin
    assert captured["use_cache"] is True


@pytest.mark.parametrize("viewer", [_user(7), _user(99, admin=True)])
def test_task_detail_projects_owner_and_admin_identically(
    monkeypatch: pytest.MonkeyPatch,
    viewer: CurrentUser,
) -> None:
    internal = _task_row(21, owner_id=7)
    original = deepcopy(internal)
    monkeypatch.setattr(operations_routes, "get_task_run", lambda _task_id: internal)

    public = operations_routes.get_task_api(21, user=viewer)["data"]

    _assert_public_projection(internal, public)
    assert internal == original


@pytest.mark.parametrize("viewer", [_user(7), _user(99, admin=True)])
def test_task_cancel_projects_owner_and_admin_without_changing_cancel_semantics(
    monkeypatch: pytest.MonkeyPatch,
    viewer: CurrentUser,
) -> None:
    existing = _task_row(31, owner_id=7)
    cancelled = {**_task_row(31, owner_id=7), "cancellation_requested": True, "updated_at": "later"}
    original_existing = deepcopy(existing)
    original_cancelled = deepcopy(cancelled)
    monkeypatch.setattr(operations_routes, "get_task_run", lambda _task_id: existing)
    monkeypatch.setattr(operations_routes, "request_task_cancellation", lambda _task_id: cancelled)

    response = operations_routes.cancel_task_api(31, user=viewer)
    public = response["data"]

    _assert_public_projection(cancelled, public)
    assert public["cancellation_requested"] is True
    assert response["message"] == "task cancellation requested"
    assert existing == original_existing
    assert cancelled == original_cancelled


@pytest.mark.parametrize("route", ["detail", "cancel"])
def test_non_owner_task_routes_remain_not_found(
    monkeypatch: pytest.MonkeyPatch,
    route: str,
) -> None:
    internal = _task_row(41, owner_id=7)
    monkeypatch.setattr(operations_routes, "get_task_run", lambda _task_id: internal)
    monkeypatch.setattr(
        operations_routes,
        "request_task_cancellation",
        lambda _task_id: pytest.fail("non-owner reached cancellation write"),
    )

    with pytest.raises(HTTPException) as exc_info:
        if route == "detail":
            operations_routes.get_task_api(41, user=_user(8))
        else:
            operations_routes.cancel_task_api(41, user=_user(8))

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "task not found"


def test_internal_get_and_worker_handler_keep_original_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.workers import tasks as worker_tasks

    internal = _task_row(51, owner_id=7)
    original_payload = deepcopy(internal["payload"])
    monkeypatch.setattr(task_run_creation_service, "fetch_one", lambda *_args, **_kwargs: internal)

    fetched = task_run_service.get_task_run(51)
    assert fetched is internal
    assert fetched["payload"] == original_payload

    projected = task_run_service.project_public_task_run(fetched)
    assert projected["payload"] is None
    assert fetched["payload"] == original_payload

    seen: dict[str, Any] = {}
    monkeypatch.setattr(worker_tasks, "get_task_run", lambda _task_id: fetched)
    monkeypatch.setattr(worker_tasks, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_running",
        lambda _task_id, stage: {**fetched, "status": "running", "deadline_at": None},
    )

    def handler(_task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        seen["payload"] = payload
        return {"ok": True}

    monkeypatch.setattr(worker_tasks, "get_task_handler", lambda _task_type: handler)
    monkeypatch.setattr(
        worker_tasks,
        "mark_task_succeeded",
        lambda _task_id, result: {"status": "succeeded", "result": result},
    )

    result = worker_tasks.run_task_inline(51)

    assert result == {"status": "succeeded", "result": {"ok": True}}
    assert seen["payload"] is fetched["payload"]
    assert seen["payload"] == original_payload
