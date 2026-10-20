from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api.operations_routes import _current_user_task_payload, _optional_int
from src.services.ops.auth_service import CurrentUser


def test_task_payload_rebinds_user_scope_and_keeps_profile_choice() -> None:
    user = CurrentUser(
        id=11,
        username="alice",
        display_name="Alice",
        email=None,
        role="USER",
        status="ACTIVE",
    )

    payload = _current_user_task_payload(
        {
            "family_id": 999,
            "user_id": 888,
            "created_by_user_id": 777,
            "account_id": 666,
            "llm_profile_id": 123,
            "ts_code": "000630.SZ",
        },
        user=user,
        account_id=22,
    )

    assert payload["family_id"] == 11
    assert payload["user_id"] == 11
    assert payload["account_id"] == 22
    assert payload["llm_profile_id"] == 123
    assert payload["ts_code"] == "000630.SZ"
    assert "created_by_user_id" not in payload


def test_task_llm_profile_id_parser_rejects_invalid_values() -> None:
    assert _optional_int(None) is None
    assert _optional_int("") is None
    assert _optional_int("123") == 123

    with pytest.raises(HTTPException) as exc_info:
        _optional_int("abc")

    assert exc_info.value.status_code == 400
    assert "llm_profile_id" in str(exc_info.value.detail)


def test_llm_profile_scope_guard_requires_current_user_and_enabled_profile() -> None:
    source = Path("src/services/ops/config_service.py").read_text(encoding="utf-8")
    guard = source[source.index("def assert_llm_profile_usable") :]

    assert "WHERE id = :profile_id" in guard
    assert "AND user_id = :user_id" in guard
    assert "AND enabled IS TRUE" in guard
    assert 'raise LookupError("LLM Profile 不存在、未启用或不属于当前用户")' in guard


def test_llm_profile_update_delete_do_not_leak_or_orphan_credentials() -> None:
    source = Path("src/services/ops/config_service.py").read_text(encoding="utf-8")
    update = source[source.index("def update_llm_profile") : source.index("def set_default_llm_profile")]
    delete = source[source.index("def delete_llm_profile") : source.index("def get_llm_runtime_profile")]

    assert "SELECT encrypted_api_key FROM llm_profiles WHERE id = :profile_id AND user_id = :user_id" in update
    assert '"encrypted_api_key": encrypted or existing["encrypted_api_key"]' in update
    assert "DELETE FROM llm_profiles" in delete
    assert "WHERE id = :profile_id AND user_id = :user_id" in delete
    assert "WHERE user_id = :user_id AND enabled IS TRUE" in delete
    assert "SET is_default = true" in delete


def test_auth_and_admin_boundaries_are_registered_for_config_and_scheduler() -> None:
    config_routes = Path("src/api/config_routes.py").read_text(encoding="utf-8")
    operations_routes = Path("src/api/operations_routes.py").read_text(encoding="utf-8")
    main = Path("src/main.py").read_text(encoding="utf-8")

    assert "allow_origins=_allowed_origins()" in main
    assert "def _origin_allowed" in main
    assert "CSRF_COOKIE_NAME" in main
    assert "CSRF_HEADER_NAME" in main
    assert "not _csrf_valid(request)" in main
    assert "origin not allowed" in main
    assert "csrf token missing or invalid" in main
    assert "PUBLIC_AUTH_PATHS" in main
    assert '"/auth/login"' in main
    assert '"/config/llm/profiles"' not in main[main.index("PUBLIC_AUTH_PATHS") : main.index("def _auth_public_path")]
    assert "actor: CurrentUser = Depends(admin_user)" in config_routes
    assert "def get_system_tushare_config_api(_: CurrentUser = Depends(current_user))" in config_routes
    assert "def scheduler_start_api(_user: CurrentUser = Depends(admin_user))" in operations_routes
    assert "def scheduler_stop_api(_user: CurrentUser = Depends(admin_user))" in operations_routes
    assert "def scheduler_trigger_job_api(name: str, _user: CurrentUser = Depends(admin_user))" in operations_routes


def test_csrf_and_origin_security_are_wired_through_backend() -> None:
    main = Path("src/main.py").read_text(encoding="utf-8")
    auth_service = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")
    auth_routes = Path("src/api/auth_routes.py").read_text(encoding="utf-8")
    settings = Path("src/config/settings.py").read_text(encoding="utf-8")
    env_example = Path(".env.example").read_text(encoding="utf-8")

    assert 'CSRF_COOKIE_NAME = "a_stock_csrf"' in auth_service
    assert 'CSRF_HEADER_NAME = "x-csrf-token"' in auth_service
    assert "hmac.compare_digest(cookie_token, header_token)" in main
    assert "request.method not in SAFE_METHODS" in main
    assert "not using_bearer" in main
    assert "expose_headers=[CSRF_HEADER_NAME]" in main
    assert "def _attach_csrf_token" in main
    assert "response.delete_cookie(CSRF_COOKIE_NAME" in auth_routes
    assert "cors_allowed_origins" in settings
    assert "CORS_ALLOWED_ORIGINS=" in env_example


def test_csrf_and_same_origin_helpers_accept_only_matching_tokens() -> None:
    from src import main

    good_request = SimpleNamespace(cookies={"a_stock_csrf": "token-1"}, headers={"x-csrf-token": "token-1"})
    missing_header = SimpleNamespace(cookies={"a_stock_csrf": "token-1"}, headers={})
    mismatched = SimpleNamespace(cookies={"a_stock_csrf": "token-1"}, headers={"x-csrf-token": "token-2"})

    assert main._csrf_valid(good_request)
    assert not main._csrf_valid(missing_header)
    assert not main._csrf_valid(mismatched)
    assert main._same_origin("http://127.0.0.1:5173", "127.0.0.1:5173", "http")
    assert not main._same_origin("https://evil.example", "127.0.0.1:5173", "http")
