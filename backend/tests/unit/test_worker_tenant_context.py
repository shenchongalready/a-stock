from __future__ import annotations

from typing import Any

import pytest

from src.infrastructure.tenant_context import DB_ROLE_BYPASS, DB_ROLE_RUNTIME, current_db_role, current_user_id
from src.workers import tasks as worker_tasks


pytestmark = pytest.mark.unit


def test_needs_bypass_task_runs_with_bypass_db_role() -> None:
    seen: dict[str, Any] = {}

    def handler(task_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        seen["task_id"] = task_id
        seen["payload"] = payload
        seen["db_role"] = current_db_role()
        seen["user_id"] = current_user_id()
        return {"ok": True}

    result = worker_tasks._run_handler_with_tenant_context(
        handler,
        101,
        "alert.evaluation",
        {"limit": 1},
    )

    assert result == {"ok": True}
    assert seen == {"task_id": 101, "payload": {"limit": 1}, "db_role": DB_ROLE_BYPASS, "user_id": None}
    assert current_db_role() is None
    assert current_user_id() is None


def test_should_scope_task_sets_and_resets_user_context() -> None:
    seen: dict[str, Any] = {}

    def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
        seen["db_role"] = current_db_role()
        seen["user_id"] = current_user_id()
        return {"ok": True}

    worker_tasks._run_handler_with_tenant_context(
        handler,
        102,
        "portfolio.risk_snapshot",
        {"user_id": "88", "account_id": 3},
    )

    assert seen == {"db_role": DB_ROLE_RUNTIME, "user_id": 88}
    assert current_db_role() is None
    assert current_user_id() is None


def test_should_scope_task_without_user_id_keeps_context_empty() -> None:
    seen: dict[str, Any] = {}

    def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
        seen["db_role"] = current_db_role()
        seen["user_id"] = current_user_id()
        return {"ok": True}

    worker_tasks._run_handler_with_tenant_context(handler, 103, "news.incremental_sync", {})

    assert seen == {"db_role": None, "user_id": None}
