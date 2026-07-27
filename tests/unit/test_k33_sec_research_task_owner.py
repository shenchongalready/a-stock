"""K-33 SEC-RESEARCH-TASK-OWNER route ownership and dispatch boundary."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import re
from threading import Lock
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from src.api import auth_dependencies, operations_routes, research_data_routes
from src.api.auth_dependencies import current_user
from src.domain.schemas import ResearchPdfAnalysisRequest
from src.infrastructure.exceptions import register_exception_handlers
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.services.data_sync.task_run_creation_service import TaskRunRecord
from src.services.ops.auth_service import CurrentUser


pytestmark = pytest.mark.unit

USER = CurrentUser(7, "owner", None, None, "USER", "ACTIVE")
OTHER = CurrentUser(8, "other", None, None, "USER", "ACTIVE")
ADMIN = CurrentUser(9, "admin", None, None, "ADMIN", "ACTIVE")
INTERNAL_FIELDS = {"execution_token", "worker_id", "lease_expires_at", "run_generation"}


def _task(task_id: int = 701, *, user_id: int = 7, status: str = "queued") -> dict[str, Any]:
    return {
        "id": task_id,
        "task_type": "research.pdf_analysis",
        "queue_name": "backfill",
        "status": status,
        "payload": {"info_code": "R-001", "max_pages": 12, "max_chars": 30000},
        "created_by_user_id": user_id,
        "execution_token": "internal-token",
        "worker_id": "worker-backfill",
        "lease_expires_at": "2026-07-21T12:00:00Z",
        "run_generation": 3,
    }


def _payload(*, info_code: str = "R-001", key: str | None = "client-key") -> ResearchPdfAnalysisRequest:
    return ResearchPdfAnalysisRequest(max_pages=12, max_chars=30000, idempotency_key=key)


def _app(user: CurrentUser | None) -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(research_data_routes.router)
    app.include_router(operations_routes.router)
    if user is not None:
        app.dependency_overrides[current_user] = lambda: user
    return app


def test_research_async_anonymous_is_401_before_task_creation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth_dependencies, "get_user_by_api_token", lambda token: None)
    monkeypatch.setattr(auth_dependencies, "get_user_by_session_token", lambda token: None)
    monkeypatch.setattr(
        research_data_routes,
        "create_task_run",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("anonymous request reached task creation")),
    )

    response = TestClient(_app(None)).post("/research/insights/R-001/async", json={})

    assert response.status_code == 401
    assert response.json() == {"detail": "authentication required"}


def test_research_async_scopes_owner_key_and_projects_public_task_without_mutation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    internal = _task()
    checksum = json.dumps(internal, sort_keys=True)
    created: list[dict[str, Any]] = []
    dispatched: list[int] = []

    def fake_create(**kwargs: Any) -> TaskRunRecord:
        created.append(copy.deepcopy(kwargs))
        return TaskRunRecord(internal, created=True)

    monkeypatch.setattr(research_data_routes, "create_task_run", fake_create)
    monkeypatch.setattr(research_data_routes, "get_task_run", lambda task_id: internal)
    monkeypatch.setattr(
        research_data_routes,
        "enqueue_task_run",
        lambda task_id: dispatched.append(task_id) or {"message_id": "broker-1"},
    )

    response = research_data_routes.research_pdf_insights_async_api(" R-001 ", _payload(), user=USER)

    assert created == [
        {
            "task_type": "research.pdf_analysis",
            "payload": {"info_code": "R-001", "max_pages": 12, "max_chars": 30000},
            "idempotency_key": "user:7:research.pdf_analysis:client-key",
            "created_by_user_id": 7,
            "max_retries": 1,
            "retry_delay_seconds": 60,
        }
    ]
    assert dispatched == [701]
    assert response["data"]["dispatch"] == {"message_id": "broker-1"}
    public_task = response["data"]["task"]
    assert public_task["payload"] is None
    assert INTERNAL_FIELDS.isdisjoint(public_task)
    assert json.dumps(internal, sort_keys=True) == checksum


def test_same_user_same_canonical_reuses_task_and_dispatches_once(monkeypatch: pytest.MonkeyPatch) -> None:
    internal = _task()
    calls = 0
    dispatches: list[int] = []

    def fake_create(**kwargs: Any) -> TaskRunRecord:
        nonlocal calls
        calls += 1
        return TaskRunRecord(internal, created=calls == 1, reuse_reason=None if calls == 1 else "idempotency_key")

    monkeypatch.setattr(research_data_routes, "create_task_run", fake_create)
    monkeypatch.setattr(research_data_routes, "get_task_run", lambda task_id: internal)
    monkeypatch.setattr(research_data_routes, "enqueue_task_run", lambda task_id: dispatches.append(task_id) or {"id": "m1"})

    first = research_data_routes.research_pdf_insights_async_api("R-001", _payload(), user=USER)
    second = research_data_routes.research_pdf_insights_async_api("R-001", _payload(), user=USER)

    assert first["data"]["task"]["id"] == second["data"]["task"]["id"] == 701
    assert first["data"]["dispatch"] == {"id": "m1"}
    assert second["data"]["dispatch"] is None
    assert dispatches == [701]


def test_same_client_key_isolated_by_user_and_task_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    keys: list[tuple[int, str | None]] = []

    def fake_create(**kwargs: Any) -> TaskRunRecord:
        user_id = int(kwargs["created_by_user_id"])
        keys.append((user_id, kwargs["idempotency_key"]))
        return TaskRunRecord(_task(700 + user_id, user_id=user_id), created=True)

    monkeypatch.setattr(research_data_routes, "create_task_run", fake_create)
    monkeypatch.setattr(research_data_routes, "get_task_run", lambda task_id: None)
    monkeypatch.setattr(research_data_routes, "enqueue_task_run", lambda task_id: {"id": f"m-{task_id}"})

    owner_result = research_data_routes.research_pdf_insights_async_api("R-001", _payload(), user=USER)
    other_result = research_data_routes.research_pdf_insights_async_api("R-001", _payload(), user=OTHER)

    assert keys == [
        (7, "user:7:research.pdf_analysis:client-key"),
        (8, "user:8:research.pdf_analysis:client-key"),
    ]
    assert owner_result["data"]["task"]["id"] != other_result["data"]["task"]["id"]


def test_different_canonical_same_key_maps_to_existing_409(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        research_data_routes,
        "create_task_run",
        lambda **kwargs: (_ for _ in ()).throw(
            TaskConcurrencyConflict(task_type="research.pdf_analysis", existing_task_id=701)
        ),
    )
    client = TestClient(_app(USER), raise_server_exceptions=False)

    response = client.post(
        "/research/insights/R-OTHER/async",
        json={"idempotency_key": "client-key"},
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "task already running with different parameters: research.pdf_analysis existing_task_id=701"
    }


def test_six_concurrent_reuses_produce_one_task_and_one_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    internal = _task()
    lock = Lock()
    created = False
    rows = 0
    dispatches = 0

    def fake_create(**kwargs: Any) -> TaskRunRecord:
        nonlocal created, rows
        with lock:
            is_creator = not created
            created = True
            rows = 1
        return TaskRunRecord(internal, created=is_creator, reuse_reason=None if is_creator else "idempotency_key")

    def fake_dispatch(task_id: int) -> dict[str, Any]:
        nonlocal dispatches
        with lock:
            dispatches += 1
        return {"message_id": "single"}

    monkeypatch.setattr(research_data_routes, "create_task_run", fake_create)
    monkeypatch.setattr(research_data_routes, "get_task_run", lambda task_id: internal)
    monkeypatch.setattr(research_data_routes, "enqueue_task_run", fake_dispatch)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(
            pool.map(
                lambda _: research_data_routes.research_pdf_insights_async_api("R-001", _payload(), user=USER),
                range(6),
            )
        )

    assert {result["data"]["task"]["id"] for result in results} == {701}
    assert sum(result["data"]["dispatch"] is not None for result in results) == 1
    assert rows == 1
    assert dispatches == 1


def test_dispatch_failed_recovery_reuses_id_and_dispatches_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    internal = _task()
    creates = 0
    dispatches = 0
    failed_marks: list[dict[str, Any]] = []

    def fake_create(**kwargs: Any) -> TaskRunRecord:
        nonlocal creates
        creates += 1
        return TaskRunRecord(internal, created=True, reuse_reason="dispatch_failed_recovered" if creates > 1 else None)

    def fake_dispatch(task_id: int) -> dict[str, Any]:
        nonlocal dispatches
        dispatches += 1
        if dispatches == 1:
            raise RuntimeError("broker DSN=redis://secret /Users/private.sock")
        return {"message_id": "recovered"}

    monkeypatch.setattr(research_data_routes, "create_task_run", fake_create)
    monkeypatch.setattr(research_data_routes, "get_task_run", lambda task_id: internal)
    monkeypatch.setattr(research_data_routes, "enqueue_task_run", fake_dispatch)
    monkeypatch.setattr(
        research_data_routes,
        "mark_task_failed",
        lambda task_id, **kwargs: failed_marks.append({"task_id": task_id, **kwargs}),
    )

    with pytest.raises(HTTPException) as failed:
        research_data_routes.research_pdf_insights_async_api("R-001", _payload(), user=USER)
    recovered = research_data_routes.research_pdf_insights_async_api("R-001", _payload(), user=USER)

    assert failed.value.status_code == 503
    assert re.fullmatch(
        r"Task failed unexpectedly\. Reference: TASK-ERR-[A-F0-9]{32}",
        str(failed.value.detail),
    )
    assert "redis://" not in str(failed.value.detail)
    assert failed_marks[0]["task_id"] == 701
    assert failed_marks[0]["error_code"] == "DISPATCH_FAILED"
    assert failed_marks[0]["error_summary"] == failed.value.detail
    assert recovered["data"]["task"]["id"] == 701
    assert recovered["data"]["dispatch"] == {"message_id": "recovered"}
    assert creates == dispatches == 2


@pytest.mark.parametrize(
    ("viewer", "expected_status"),
    [(USER, 200), (OTHER, 404), (ADMIN, 200)],
    ids=("owner", "other-user", "admin"),
)
def test_public_task_polling_enforces_owner_and_admin_projection(
    monkeypatch: pytest.MonkeyPatch,
    viewer: CurrentUser,
    expected_status: int,
) -> None:
    internal = _task()
    checksum = json.dumps(internal, sort_keys=True)
    monkeypatch.setattr(operations_routes, "get_task_run", lambda task_id: internal)
    response = TestClient(_app(viewer)).get("/tasks/701")

    assert response.status_code == expected_status
    if expected_status == 200:
        public_task = response.json()["data"]
        assert public_task["payload"] is None
        assert INTERNAL_FIELDS.isdisjoint(public_task)
    else:
        assert response.json() == {"detail": "task not found"}
    assert json.dumps(internal, sort_keys=True) == checksum
