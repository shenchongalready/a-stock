from __future__ import annotations
import pytest

import asyncio
from types import SimpleNamespace

from starlette.responses import Response

from src import main
from src.infrastructure import postgres
from src.infrastructure.tenant_context import (
    DB_ROLE_BYPASS,
    DB_ROLE_OWNER,
    current_user_id,
    db_role_context,
    reset_current_user_id,
    set_current_user_id,
)
from src.services.ops.auth_service import CurrentUser


pytestmark = pytest.mark.unit


class _FakeSession:
    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, object]]] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def execute(self, statement, params=None):
        self.statements.append((str(statement), params or {}))
        return object()

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def test_current_user_id_contextvar_set_and_reset() -> None:
    assert current_user_id() is None
    token = set_current_user_id(42)
    try:
        assert current_user_id() == 42
    finally:
        reset_current_user_id(token)
    assert current_user_id() is None


def test_session_scope_sets_tenant_context_once_per_transaction(monkeypatch) -> None:
    fake = _FakeSession()
    monkeypatch.setattr(postgres, "get_session_factory", lambda: lambda: fake)

    token = set_current_user_id(7)
    try:
        with postgres.session_scope() as session:
            session.execute(postgres._text("SELECT 1"))
    finally:
        reset_current_user_id(token)

    set_local_statements = [sql for sql, _params in fake.statements if "app.current_user_id" in sql]
    assert len(set_local_statements) == 1
    assert fake.statements[0][1] == {"user_id": "7"}
    assert fake.committed
    assert fake.closed


def test_session_scope_without_user_context_does_not_set_tenant(monkeypatch) -> None:
    fake = _FakeSession()
    monkeypatch.setattr(postgres, "get_session_factory", lambda: lambda: fake)

    with postgres.session_scope() as session:
        session.execute(postgres._text("SELECT 1"))

    assert all("app.current_user_id" not in sql for sql, _params in fake.statements)
    assert fake.committed
    assert fake.closed


def test_rls_routing_is_disabled_without_switch_or_passwords(monkeypatch) -> None:
    monkeypatch.setattr(postgres.settings, "rls_enforce", False)
    monkeypatch.setattr(postgres.settings, "postgres_app_password", "app-secret")
    monkeypatch.setattr(postgres.settings, "postgres_job_password", "job-secret")
    assert postgres.rls_enforcement_enabled() is False
    assert postgres._engine_key() == postgres.ENGINE_OWNER

    monkeypatch.setattr(postgres.settings, "rls_enforce", True)
    monkeypatch.setattr(postgres.settings, "postgres_app_password", "")
    assert postgres.rls_enforcement_enabled() is False
    assert postgres._engine_key() == postgres.ENGINE_OWNER


def test_rls_routing_selects_runtime_bypass_and_owner(monkeypatch) -> None:
    monkeypatch.setattr(postgres.settings, "rls_enforce", True)
    monkeypatch.setattr(postgres.settings, "postgres_app_password", "app-secret")
    monkeypatch.setattr(postgres.settings, "postgres_job_password", "job-secret")

    assert postgres.rls_enforcement_enabled() is True
    assert postgres._engine_key() == postgres.ENGINE_APP
    with db_role_context(DB_ROLE_BYPASS):
        assert postgres._engine_key() == postgres.ENGINE_JOB
    with db_role_context(DB_ROLE_OWNER):
        assert postgres._engine_key() == postgres.ENGINE_OWNER


def test_role_dsn_uses_configured_role_credentials(monkeypatch) -> None:
    monkeypatch.setattr(
        postgres.settings,
        "postgres_dsn",
        "postgresql+psycopg://a_stock:owner-secret@127.0.0.1:5432/a_stock",
    )
    monkeypatch.setattr(postgres.settings, "postgres_app_password", "app-secret")
    monkeypatch.setattr(postgres.settings, "postgres_job_password", "job-secret")

    assert "a_stock_app:app-secret" in postgres._dsn_for_engine(postgres.ENGINE_APP)
    assert "a_stock_job:job-secret" in postgres._dsn_for_engine(postgres.ENGINE_JOB)


def test_auth_middleware_sets_and_resets_tenant_context(monkeypatch) -> None:
    request = SimpleNamespace(
        method="GET",
        url=SimpleNamespace(path="/private", scheme="http"),
        headers={},
        cookies={},
        state=SimpleNamespace(),
    )
    user = CurrentUser(
        id=55,
        username="tenant-user",
        display_name=None,
        email=None,
        role="USER",
        status="ACTIVE",
    )
    monkeypatch.setattr(main, "auth_status", lambda: {"required": True})
    monkeypatch.setattr(main, "get_user_by_api_token", lambda _token: None)
    monkeypatch.setattr(main, "get_user_by_session_token", lambda _cookie: user)

    async def call_next(_request):
        assert current_user_id() == 55
        return Response("ok")

    response = asyncio.run(main.enforce_authentication(request, call_next))

    assert response.status_code == 200
    assert current_user_id() is None
