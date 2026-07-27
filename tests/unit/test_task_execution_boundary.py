from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Event
from typing import Any

import pytest

from src.infrastructure import postgres
from src.infrastructure.request_query_cancellation import (
    ClientDisconnected,
    DisconnectQueryCancelMiddleware,
    RequestQueryCancellation,
    is_cancellable_heavy_get,
    request_query_cancellation_context,
)
from src.infrastructure.task_execution_context import (
    TaskDeadlineExceeded,
    current_statement_timeout_ms,
    task_deadline_context,
    task_statement_timeout,
)
from src.services.data_sync import task_run_service


pytestmark = pytest.mark.unit


@dataclass
class FakeClock:
    value: datetime

    def __call__(self) -> datetime:
        return self.value


def test_statement_timeout_is_capped_by_current_remaining_cleanup_budget() -> None:
    now = datetime(2026, 7, 17, 10, 0, tzinfo=timezone.utc)
    clock = FakeClock(now)

    with task_statement_timeout(120_000), task_deadline_context(
        task_id=7,
        deadline_at=now + timedelta(seconds=38.6),
        cleanup_grace_seconds=30,
        cancellation_check=lambda: False,
        clock=clock,
    ):
        assert current_statement_timeout_ms() == 8_600
        clock.value += timedelta(seconds=5)
        assert current_statement_timeout_ms() == 3_600


def test_statement_timeout_keeps_tighter_queue_default_and_fails_at_cutoff() -> None:
    now = datetime(2026, 7, 17, 10, 0, tzinfo=timezone.utc)
    clock = FakeClock(now)

    with task_statement_timeout(10_000), task_deadline_context(
        task_id=8,
        deadline_at=now + timedelta(seconds=50),
        cleanup_grace_seconds=30,
        cancellation_check=lambda: False,
        clock=clock,
    ):
        assert current_statement_timeout_ms() == 10_000
        clock.value += timedelta(seconds=20)
        with pytest.raises(TaskDeadlineExceeded) as exc_info:
            current_statement_timeout_ms()

    assert exc_info.value.stage == "db.transaction.begin"


def test_session_scope_rolls_back_when_deadline_expires_before_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 7, 17, 10, 0, tzinfo=timezone.utc)
    clock = FakeClock(now)

    class FakeSession:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, str] | None]] = []
            self.committed = False
            self.rolled_back = False
            self.closed = False

        def execute(self, sql: Any, params: dict[str, str] | None = None) -> None:
            self.calls.append((str(sql), params))

        def commit(self) -> None:
            self.committed = True

        def rollback(self) -> None:
            self.rolled_back = True

        def close(self) -> None:
            self.closed = True

    session = FakeSession()
    monkeypatch.setattr(postgres, "get_session_factory", lambda: lambda: session)
    monkeypatch.setattr(postgres, "_text", lambda value: value)

    with task_statement_timeout(120_000), task_deadline_context(
        task_id=9,
        deadline_at=now + timedelta(seconds=40),
        cleanup_grace_seconds=30,
        cancellation_check=lambda: False,
        clock=clock,
    ), pytest.raises(TaskDeadlineExceeded) as exc_info:
        with postgres.session_scope() as active:
            active.execute("INSERT business_row")
            clock.value += timedelta(seconds=10)

    assert session.calls[0] == (
        "SELECT set_config('statement_timeout', :statement_timeout_ms, true)",
        {"statement_timeout_ms": "10000"},
    )
    assert session.committed is False
    assert session.rolled_back is True
    assert session.closed is True
    assert exc_info.value.stage == "db.transaction.before_commit"


def test_success_transition_clears_stale_redispatch_error(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_returning(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(sql=sql, params=params)
        return {"id": params["task_id"], "status": "succeeded", "error_code": None, "payload": {}}

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_returning)
    monkeypatch.setattr(task_run_service, "_release_terminal_flight", lambda _row: None)

    result = task_run_service.mark_task_succeeded(44, result={"ok": True}, execution_token="unit-token")

    assert "error_code = NULL" in captured["sql"]
    assert "error_summary = NULL" in captured["sql"]
    assert result and result["error_code"] is None


@pytest.mark.parametrize(
    "path",
    [
        "/admin/data-sync/backfill-plan",
        "/admin/timescale/reconciliation",
        "/admin/timescale/diff",
        "/admin/timescale/replay-plan",
        "/admin/timescale/market-signals/quality",
        "/admin/news/governance-audit",
        "/analytics/portfolio/attribution",
        "/analytics/stocks/600000.SH/factor-history-summary",
        "/news/search",
    ],
)
def test_audited_heavy_get_paths_are_disconnect_cancellable(path: str) -> None:
    assert is_cancellable_heavy_get({"type": "http", "method": "GET", "path": path}) is True
    assert is_cancellable_heavy_get({"type": "http", "method": "POST", "path": path}) is False


def test_disconnect_cancels_active_session_and_forces_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    query_started = Event()
    query_cancelled = Event()

    class FakeDriverConnection:
        cancel_calls = 0

        def cancel(self) -> None:
            self.cancel_calls += 1
            query_cancelled.set()

    driver = FakeDriverConnection()

    class FakeSession:
        committed = False
        rolled_back = False
        closed = False

        def connection(self):  # noqa: ANN201
            return type("Connection", (), {"connection": type("PoolProxy", (), {"driver_connection": driver})()})()

        def execute(self, sql: Any, params: dict[str, Any] | None = None) -> None:
            if str(sql) == "SELECT heavy_scan":
                query_started.set()
                assert query_cancelled.wait(timeout=2), "disconnect did not cancel the active query"
                raise RuntimeError("query cancelled")

        def commit(self) -> None:
            self.committed = True

        def rollback(self) -> None:
            self.rolled_back = True

        def close(self) -> None:
            self.closed = True

    session = FakeSession()
    monkeypatch.setattr(postgres, "get_session_factory", lambda: lambda: session)
    monkeypatch.setattr(postgres, "_text", lambda value: value)

    async def scenario() -> None:
        receive_count = 0

        async def upstream_receive() -> dict[str, Any]:
            nonlocal receive_count
            receive_count += 1
            if receive_count == 1:
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.to_thread(query_started.wait, 2)
            return {"type": "http.disconnect"}

        async def downstream(scope, receive, send) -> None:  # noqa: ANN001
            assert (await receive())["type"] == "http.request"

            def run_query() -> None:
                with pytest.raises(RuntimeError, match="query cancelled"):
                    with postgres.session_scope() as active:
                        active.execute("SELECT heavy_scan")

            await asyncio.to_thread(run_query)

        middleware = DisconnectQueryCancelMiddleware(downstream)
        await middleware(
            {"type": "http", "method": "GET", "path": "/admin/timescale/reconciliation"},
            upstream_receive,
            lambda _message: asyncio.sleep(0),
        )

    asyncio.run(scenario())

    assert driver.cancel_calls == 1
    assert session.committed is False
    assert session.rolled_back is True
    assert session.closed is True


def test_disconnect_between_query_and_commit_forces_rollback(monkeypatch: pytest.MonkeyPatch) -> None:
    driver = type("Driver", (), {"cancel": lambda self: None})()

    class FakeSession:
        committed = False
        rolled_back = False

        def connection(self):  # noqa: ANN201
            return type("Connection", (), {"connection": type("PoolProxy", (), {"driver_connection": driver})()})()

        def commit(self) -> None:
            self.committed = True

        def rollback(self) -> None:
            self.rolled_back = True

        def close(self) -> None:
            pass

    session = FakeSession()
    registry = RequestQueryCancellation()
    monkeypatch.setattr(postgres, "get_session_factory", lambda: lambda: session)

    with request_query_cancellation_context(registry), pytest.raises(ClientDisconnected):
        with postgres.session_scope():
            registry.cancel_all()

    assert session.committed is False
    assert session.rolled_back is True


def test_disconnected_registry_rejects_late_database_work() -> None:
    registry = RequestQueryCancellation()
    active = registry.register(type("Driver", (), {"cancel": lambda self: None})())
    registry.cancel_all()

    with pytest.raises(ClientDisconnected):
        active.ensure_connected()
    with pytest.raises(ClientDisconnected):
        registry.register(type("Driver", (), {"cancel": lambda self: None})())


def test_main_wires_disconnect_cancel_middleware() -> None:
    from src.main import app

    assert any(middleware.cls is DisconnectQueryCancelMiddleware for middleware in app.user_middleware)
