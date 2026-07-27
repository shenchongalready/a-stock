from pathlib import Path
from contextlib import contextmanager

from src.api.auth_routes import router as auth_router
from src.services.ops import auth_service


def test_auth001_revision_defines_identity_tables() -> None:
    source = Path("alembic/versions/20260607_004_auth001_identity.py").read_text(encoding="utf-8")

    assert 'revision = "20260607_004"' in source
    assert 'down_revision = "20260607_003"' in source
    assert '"password_hash"' in source
    assert '"registration_invites"' in source
    assert '"auth_sessions"' in source
    assert '"auth_api_tokens"' in source
    assert '"auth_audit_logs"' in source
    assert '"password_reset_codes"' in source


def test_password_hash_is_salted_and_verifiable() -> None:
    password = "Smoke001x"
    first = auth_service._password_hash(password)
    second = auth_service._password_hash(password)

    assert password not in first
    assert first != second
    assert auth_service._verify_password(password, first)
    assert not auth_service._verify_password("wrong-password", first)


def test_auth_routes_register_required_endpoints() -> None:
    routes = {(route.path, tuple(sorted(route.methods or []))) for route in auth_router.routes}

    assert ("/auth/status", ("GET",)) in routes
    assert ("/auth/login", ("POST",)) in routes
    assert ("/auth/register", ("POST",)) in routes
    assert ("/auth/me", ("GET",)) in routes
    assert ("/auth/logout-all", ("POST",)) in routes
    assert ("/auth/tokens", ("GET",)) in routes
    assert ("/auth/tokens", ("POST",)) in routes
    assert ("/admin/users", ("GET",)) in routes
    assert ("/admin/invites", ("GET",)) in routes
    assert ("/admin/audit-logs", ("GET",)) in routes


def test_legacy_auth_token_aliases_are_removed() -> None:
    source = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")

    assert "def create_token(" not in source
    assert "def list_tokens(" not in source
    assert "def revoke_token(" not in source
    assert "def verify_token(" not in source
    assert "family_id" not in source[source.index("def create_api_token(") :]


def test_session_cookie_security_attributes_are_set() -> None:
    source = Path("src/api/auth_routes.py").read_text(encoding="utf-8")

    assert "httponly=True" in source
    assert 'secure=settings.app_env.lower() == "production"' in source
    assert 'samesite="lax"' in source
    assert 'path="/"' in source


def test_bootstrap_admin_and_invite_role_are_restricted() -> None:
    source = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")

    bootstrap = source[source.index("def bootstrap_admin") : source.index("def create_invite")]
    register = source[source.index("def register_user") : source.index("def login")]
    create_invite = source[source.index("def create_invite") : source.index("def list_invites")]

    assert "bootstrap admin is allowed only when app_users is empty" in bootstrap
    assert "SELECT COUNT(*) FROM app_users" in bootstrap
    assert "'USER'" in create_invite
    assert 'invite["role"] != "USER"' in register


def test_api_tokens_are_hashed_and_plaintext_is_returned_only_on_create() -> None:
    source = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")

    create = source[source.index("def create_api_token") : source.index("def list_api_tokens")]
    listing = source[source.index("def list_api_tokens") : source.index("def revoke_api_token")]

    assert "token_hash" in create
    assert '"token_hash": _hash_secret(token)' in create
    assert 'data["token"] = token' in create
    assert "token_hash" not in listing
    assert 'data["token"]' not in listing


def test_api_token_scope_enforcement_is_wired_into_auth_layers() -> None:
    service_source = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")
    dependency_source = Path("src/api/auth_dependencies.py").read_text(encoding="utf-8")
    main_source = Path("src/main.py").read_text(encoding="utf-8")

    assert "API_TOKEN_ALLOWED_SCOPES" in service_source
    assert "def api_token_allows_request" in service_source
    assert '"self:read"' in service_source
    assert '"self:write"' in service_source
    assert '"admin:*"' in service_source
    assert "_normalize_api_token_scopes(scopes)" in service_source
    assert "api_token_allows_request(user.api_token_scopes" in dependency_source
    assert "api token scope not permitted" in dependency_source
    assert "api_token_allows_request(user.api_token_scopes" in main_source
    assert "api token scope not permitted" in main_source


def test_auth_middleware_runs_db_lookups_outside_event_loop() -> None:
    main_source = Path("src/main.py").read_text(encoding="utf-8")
    middleware = main_source[main_source.index("async def enforce_authentication") :]

    assert "from starlette.concurrency import run_in_threadpool" in main_source
    assert "await run_in_threadpool(auth_status)" in middleware
    assert "await run_in_threadpool(get_user_by_api_token, token)" in middleware
    assert "await run_in_threadpool(get_user_by_session_token" in middleware
    assert "status = auth_status()" not in middleware
    assert "user = get_user_by_api_token(token)" not in middleware
    assert "user = get_user_by_session_token(" not in middleware


def test_auth_status_uses_ttl_cache_and_can_be_invalidated(monkeypatch) -> None:
    calls = {"count": 0}

    class ScalarResult:
        def __init__(self, value: int) -> None:
            self.value = value

        def scalar_one(self) -> int:
            return self.value

    class FakeSession:
        def execute(self, statement):
            calls["count"] += 1
            sql = str(statement)
            if "role = 'ADMIN'" in sql:
                return ScalarResult(1)
            if "status = 'ACTIVE'" in sql:
                return ScalarResult(2)
            return ScalarResult(3)

    @contextmanager
    def fake_session_scope():
        yield FakeSession()

    auth_service.invalidate_auth_status_cache()
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setattr(auth_service, "session_scope", fake_session_scope)

    first = auth_service.auth_status()
    second = auth_service.auth_status()

    assert first == second
    assert first["required"] is True
    assert calls["count"] == 3

    auth_service.invalidate_auth_status_cache()
    third = auth_service.auth_status()

    assert third == first
    assert calls["count"] == 6
    auth_service.invalidate_auth_status_cache()


def test_sensitive_routes_require_explicit_confirmation() -> None:
    auth_source = Path("src/api/auth_routes.py").read_text(encoding="utf-8")
    config_source = Path("src/api/config_routes.py").read_text(encoding="utf-8")
    service_source = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")

    assert "def require_action_confirmation" in service_source
    assert "explicit confirmation required" in service_source
    assert "confirmation text mismatch" in service_source
    assert "expected_text" in service_source
    assert "confirm_text_matched" in service_source
    assert "def get_public_user" in service_source
    assert "require_password_reauth" not in service_source
    assert "current_password" not in auth_source + config_source
    assert "require_action_confirmation(" in auth_source
    assert "auth.api_token.create" in auth_source
    assert "auth.api_token.revoke" in auth_source
    assert "auth.session.revoke" in auth_source
    assert "auth.password_reset.create" in auth_source
    assert "confirm_text" in auth_source
    assert "expected_text=target[\"username\"]" in auth_source
    assert "require_action_confirmation(" in config_source
    assert "config.llm_profile.create" in config_source
    assert "config.llm_profile.update" in config_source
    assert "config.llm_profile.delete" in config_source
    assert "get_llm_profile_public" in config_source
    assert "expected_text=profile[\"name\"]" in config_source
    assert "config.system_tushare.update" in config_source


def test_password_reset_revokes_existing_sessions_and_marks_code_used() -> None:
    source = Path("src/services/ops/auth_service.py").read_text(encoding="utf-8")
    reset = source[source.index("def reset_password") : source.index("def list_audit_logs")]

    assert "UPDATE password_reset_codes SET used_at = now()" in reset
    assert "UPDATE auth_sessions" in reset
    assert "revoked_reason = 'password_reset'" in reset
    assert "failed_login_count = 0" in reset
