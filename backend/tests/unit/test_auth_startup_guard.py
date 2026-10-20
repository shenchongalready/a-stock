from __future__ import annotations

import logging

import pytest

from src.services.ops import auth_startup_guard as guard


pytestmark = pytest.mark.unit


def test_ti5_multiuser_auth_off_without_override_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    # ST-4(修复车D)后 AUTH_ENABLED 走 settings(启动读定)——测试改桩 guard 引用的 auth_enabled
    monkeypatch.setattr(guard, "auth_enabled", lambda: False)
    monkeypatch.delenv("ALLOW_INSECURE_MULTIUSER", raising=False)
    monkeypatch.setattr(guard, "active_app_user_count", lambda: 2)

    with pytest.raises(RuntimeError, match="AUTH_ENABLED=false.*cross-tenant"):
        guard.enforce_multiuser_auth_fail_closed()


def test_ti5_single_user_auth_off_is_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "auth_enabled", lambda: False)
    monkeypatch.delenv("ALLOW_INSECURE_MULTIUSER", raising=False)
    monkeypatch.setattr(guard, "active_app_user_count", lambda: 1)

    result = guard.enforce_multiuser_auth_fail_closed()

    assert result == {"auth_enabled": False, "active_users": 1, "override": False}


def test_ti5_override_allows_multiuser_auth_off_with_warning(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(guard, "auth_enabled", lambda: False)
    monkeypatch.setenv("ALLOW_INSECURE_MULTIUSER", "true")
    monkeypatch.setattr(guard, "active_app_user_count", lambda: 3)

    with caplog.at_level(logging.WARNING):
        result = guard.enforce_multiuser_auth_fail_closed()

    assert result == {"auth_enabled": False, "active_users": 3, "override": True}
    assert "INSECURE MULTIUSER AUTH OVERRIDE" in caplog.text
    assert "cross-tenant data exposure" in caplog.text


def test_ti5_auth_on_allows_without_user_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(guard, "auth_enabled", lambda: True)

    def fail_if_counted() -> int:
        raise AssertionError("active user count should not run when auth is enabled")

    monkeypatch.setattr(guard, "active_app_user_count", fail_if_counted)

    result = guard.enforce_multiuser_auth_fail_closed()

    assert result == {"auth_enabled": True, "active_users": -1, "override": False}


def test_ti5_active_user_count_is_single_count_query(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []

    def fake_fetch_val(sql: str, params: dict | None = None) -> int:
        captured.append(sql)
        assert params in (None, {})
        return 2

    monkeypatch.setattr(guard, "fetch_val", fake_fetch_val)

    assert guard.active_app_user_count() == 2
    assert captured == ["SELECT COUNT(*) FROM app_users WHERE status = 'ACTIVE'"]
