from __future__ import annotations

import pytest

from src.infrastructure.tenant_context import DB_ROLE_BYPASS, current_db_role
from src.services.ops import notification_service, watchlist_service
from src.services.ops import config_service
from src.services.llm import llm_service


pytestmark = pytest.mark.unit


def test_notification_logs_require_user_scope() -> None:
    with pytest.raises(ValueError, match="user_id is required"):
        notification_service.list_notification_logs()


def test_external_call_audits_require_user_scope() -> None:
    with pytest.raises(ValueError, match="user_id is required"):
        config_service.list_external_call_audits(user_id=None)


def test_llm_calls_require_user_or_explicit_all_users() -> None:
    with pytest.raises(ValueError, match="user is required"):
        llm_service.list_llm_calls()


def test_watchlist_requires_user_scope() -> None:
    with pytest.raises(ValueError, match="user_id is required"):
        watchlist_service.list_watchlist()


def test_watchlist_all_users_requires_explicit_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql: str, params: dict):
        captured["sql"] = sql
        captured["params"] = params
        return [{"ts_code": "000001.SZ"}]

    monkeypatch.setattr(watchlist_service, "fetch_all", fake_fetch_all)

    rows = watchlist_service.list_watchlist(include_all_users=True)

    assert rows == [{"ts_code": "000001.SZ"}]
    assert "user_id" not in captured["params"]


def test_notification_logs_all_users_uses_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    class FakeResult:
        def mappings(self):
            return self

        def all(self):
            return [{"id": 1}]

    class FakeSession:
        def execute(self, statement, params):
            seen["role"] = current_db_role()
            seen["params"] = params
            return FakeResult()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(notification_service, "session_scope", lambda: _session_context(FakeSession()))

    rows = notification_service.list_notification_logs(include_all_users=True)

    assert rows == [{"id": 1}]
    assert seen["role"] == DB_ROLE_BYPASS


def test_external_call_audits_all_users_uses_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    def fake_fetch_all(sql: str, params: dict):
        seen["role"] = current_db_role()
        return [{"id": 2}]

    monkeypatch.setattr(config_service, "fetch_all", fake_fetch_all)

    rows = config_service.list_external_call_audits(user_id=None, include_all_users=True)

    assert rows == [{"id": 2}]
    assert seen["role"] == DB_ROLE_BYPASS


def test_llm_calls_all_users_uses_bypass(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    class FakeResult:
        def mappings(self):
            return self

        def all(self):
            return [{"id": 3}]

    class FakeSession:
        def execute(self, statement, params):
            seen["role"] = current_db_role()
            seen["params"] = params
            return FakeResult()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(llm_service, "session_scope", lambda: _session_context(FakeSession()))

    rows = llm_service.list_llm_calls(include_all_users=True)

    assert rows == [{"id": 3}]
    assert seen["role"] == DB_ROLE_BYPASS


class _session_context:
    def __init__(self, session):
        self.session = session

    def __enter__(self):
        return self.session

    def __exit__(self, exc_type, exc, tb):
        return False
