from __future__ import annotations

import inspect
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.params import Depends as DependsParam
from fastapi.testclient import TestClient
from starlette.requests import Request

import src.api.analytics_routes as analytics_routes
import src.api.auth_routes as auth_routes
import src.api.management_routes as management_routes
import src.api.market_routes as market_routes
import src.api.research_data_routes as research_data_routes
from src.api import auth_dependencies
from src.api.auth_dependencies import admin_user, current_user
from src.services.ops import auth_service

pytestmark = pytest.mark.unit


def _dependencies(endpoint: Any) -> list[Any]:
    return [
        parameter.default.dependency
        for parameter in inspect.signature(endpoint).parameters.values()
        if isinstance(parameter.default, DependsParam)
    ]


# Explicit closure: every endpoint below mutates global data or manages a global
# task.  The list intentionally includes the pre-existing sync-jobs list gate so
# future edits cannot leave detail/cancel with weaker authorization than list.
_ADMIN_ONLY_ROUTES = [
    (market_routes.router, "POST", "/market/daily-quotes/sync", market_routes.sync_daily_quotes_api),
    (market_routes.router, "POST", "/market/daily-basic/sync", market_routes.sync_daily_basic_api),
    (market_routes.router, "POST", "/market/adj-factors/sync", market_routes.sync_adj_factor_api),
    (
        market_routes.router,
        "POST",
        "/market/financial-indicators/sync",
        market_routes.sync_financial_indicator_api,
    ),
    (market_routes.router, "POST", "/market/backfill", market_routes.market_backfill_api),
    (market_routes.router, "POST", "/market/backfill/async", market_routes.market_backfill_async_api),
    (market_routes.router, "POST", "/market/incremental-sync", market_routes.market_incremental_sync_api),
    (
        market_routes.router,
        "POST",
        "/market/incremental-sync/async",
        market_routes.market_incremental_sync_async_api,
    ),
    (market_routes.router, "GET", "/market/sync-jobs", market_routes.market_sync_jobs_api),
    (market_routes.router, "GET", "/market/sync-jobs/{job_id}", market_routes.market_sync_job_detail_api),
    (
        market_routes.router,
        "POST",
        "/market/sync-jobs/{job_id}/cancel",
        market_routes.market_sync_job_cancel_api,
    ),
    (
        market_routes.router,
        "POST",
        "/market/trade-calendar/sync",
        market_routes.market_trade_calendar_sync_api,
    ),
    (market_routes.router, "POST", "/market/repair/async", market_routes.market_repair_async_api),
    (
        market_routes.router,
        "POST",
        "/market/reconcile-stale",
        market_routes.market_reconcile_stale_api,
    ),
    (
        market_routes.router,
        "POST",
        "/market/cleanup-orphan",
        market_routes.market_cleanup_orphan_api,
    ),
    (management_routes.router, "POST", "/instruments", management_routes.upsert_instrument_api),
    (
        research_data_routes.router,
        "POST",
        "/analytics/announcement-insights/backfill",
        research_data_routes.announcement_insights_backfill_api,
    ),
    (
        research_data_routes.router,
        "POST",
        "/analytics/announcement-insights/backfill/async",
        research_data_routes.announcement_insights_backfill_async_api,
    ),
    (
        research_data_routes.router,
        "POST",
        "/analytics/announcement-insights/full-upgrade",
        research_data_routes.announcement_insights_full_upgrade_api,
    ),
    (
        research_data_routes.router,
        "POST",
        "/analytics/announcement-insights/full-upgrade/async",
        research_data_routes.announcement_insights_full_upgrade_async_api,
    ),
    (
        analytics_routes.router,
        "POST",
        "/analytics/stocks/{ts_code}/report-inputs/repair",
        analytics_routes.analytics_repair_report_inputs_api,
    ),
]


@pytest.mark.parametrize(
    ("router", "method", "path", "endpoint"),
    _ADMIN_ONLY_ROUTES,
    ids=lambda value: getattr(value, "__name__", str(value)),
)
def test_global_management_route_matrix_is_admin_only(router, method, path, endpoint) -> None:
    matching = [
        route
        for route in router.routes
        if route.path == path and method in (route.methods or set())
    ]
    assert len(matching) == 1
    assert matching[0].endpoint is endpoint
    assert admin_user in [dependency.call for dependency in matching[0].dependant.dependencies]
    assert admin_user in _dependencies(endpoint)


def test_admin_only_route_matrix_has_twenty_new_gates_plus_existing_list_gate() -> None:
    assert len(_ADMIN_ONLY_ROUTES) == 21
    existing_gate = (market_routes.router, "GET", "/market/sync-jobs", market_routes.market_sync_jobs_api)
    assert existing_gate in _ADMIN_ONLY_ROUTES
    assert len([route for route in _ADMIN_ONLY_ROUTES if route != existing_gate]) == 20


_NOT_ADMIN_GATED = [
    (
        market_routes.router,
        "GET",
        "/market/daily-quotes/batch",
        market_routes.latest_daily_quotes_batch_api,
    ),
    (market_routes.router, "GET", "/market/dragon-tiger", market_routes.dragon_tiger_api),
    (market_routes.router, "GET", "/market/limit-up-pool", market_routes.limit_up_pool_api),
    (
        market_routes.router,
        "GET",
        "/market/industry-fund-flow",
        market_routes.industry_fund_flow_api,
    ),
    (
        market_routes.router,
        "POST",
        "/market/holdings/sync/account",
        market_routes.sync_account_holding_market_data_api,
    ),
    (
        market_routes.router,
        "POST",
        "/market/holdings/sync/account/async",
        market_routes.sync_account_holding_market_data_async_api,
    ),
    (
        market_routes.router,
        "GET",
        "/market/holdings/ts-codes",
        market_routes.list_account_holding_ts_codes_api,
    ),
    (market_routes.router, "GET", "/market/cache-status", market_routes.market_cache_status_api),
    (
        management_routes.router,
        "GET",
        "/instruments/types",
        management_routes.list_instrument_types_api,
    ),
    (management_routes.router, "GET", "/instruments", management_routes.list_instruments_api),
    (
        management_routes.router,
        "GET",
        "/instruments/{ts_code}",
        management_routes.get_instrument_api,
    ),
    (
        research_data_routes.router,
        "GET",
        "/analytics/stocks/{ts_code}/announcement-insights",
        research_data_routes.analytics_announcement_insights_api,
    ),
    (
        analytics_routes.router,
        "GET",
        "/analytics/stocks/{ts_code}/report-readiness",
        analytics_routes.analytics_stock_report_readiness_api,
    ),
    (
        analytics_routes.router,
        "GET",
        "/analytics/report-readiness/scan",
        analytics_routes.analytics_report_readiness_scan_api,
    ),
    (
        analytics_routes.router,
        "POST",
        "/analytics/report-readiness/repair",
        analytics_routes.analytics_report_readiness_repair_api,
    ),
]


@pytest.mark.parametrize(
    ("router", "method", "path", "endpoint"),
    _NOT_ADMIN_GATED,
    ids=lambda value: getattr(value, "__name__", str(value)),
)
def test_read_and_account_scoped_routes_are_not_over_gated(router, method, path, endpoint) -> None:
    matching = [
        route
        for route in router.routes
        if route.path == path and method in (route.methods or set())
    ]
    assert len(matching) == 1
    assert matching[0].endpoint is endpoint
    assert admin_user not in [dependency.call for dependency in matching[0].dependant.dependencies]
    assert admin_user not in _dependencies(endpoint)


@pytest.mark.parametrize(
    "endpoint",
    [
        market_routes.sync_account_holding_market_data_api,
        market_routes.sync_account_holding_market_data_async_api,
        market_routes.list_account_holding_ts_codes_api,
        market_routes.market_cache_status_api,
        analytics_routes.analytics_report_readiness_scan_api,
        analytics_routes.analytics_report_readiness_repair_api,
    ],
    ids=lambda endpoint: endpoint.__name__,
)
def test_account_scoped_routes_keep_current_user_dependency(endpoint) -> None:
    assert current_user in _dependencies(endpoint)


def test_admin_dependency_three_states(monkeypatch) -> None:
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/market/backfill",
            "headers": [],
            "query_string": b"",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 50000),
        }
    )
    monkeypatch.setattr(auth_dependencies, "get_user_by_api_token", lambda _token: None)
    monkeypatch.setattr(auth_dependencies, "get_user_by_session_token", lambda _token: None)
    with pytest.raises(HTTPException) as anonymous:
        current_user(request=request, authorization=None, session_cookie=None)
    assert anonymous.value.status_code == 401

    ordinary_user = SimpleNamespace(is_admin=False)
    with pytest.raises(HTTPException) as forbidden:
        admin_user(user=ordinary_user)
    assert forbidden.value.status_code == 403

    administrator = SimpleNamespace(is_admin=True)
    assert admin_user(user=administrator) is administrator


def test_admin_dependency_returns_original_user_and_enters_handler() -> None:
    app = FastAPI()
    administrator = SimpleNamespace(id=7, is_admin=True)
    entered: list[Any] = []

    @app.get("/protected")
    def protected(user=Depends(admin_user)):
        entered.append(user)
        return {"user_id": user.id}

    app.dependency_overrides[current_user] = lambda: administrator
    response = TestClient(app).get("/protected")

    assert response.status_code == 200
    assert response.json() == {"user_id": 7}
    assert entered == [administrator]


class _Result:
    def __init__(self, *, scalar: int | None = None, row: dict[str, Any] | None = None) -> None:
        self._scalar = scalar
        self._row = row

    def scalar_one(self) -> int:
        assert self._scalar is not None
        return self._scalar

    def mappings(self) -> _Result:
        return self

    def one(self) -> dict[str, Any]:
        assert self._row is not None
        return self._row

    def one_or_none(self) -> dict[str, Any] | None:
        return self._row


class _AuthSession:
    def __init__(
        self,
        *,
        bootstrap_count: int = 0,
        target: dict[str, Any] | None = None,
        active_admins: int = 1,
    ) -> None:
        self.bootstrap_count = bootstrap_count
        self.target = target
        self.active_admins = active_admins
        self.statements: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement, params=None) -> _Result:
        sql = " ".join(str(statement).split())
        self.statements.append((sql, dict(params or {})))
        if "pg_advisory_xact_lock" in sql:
            return _Result()
        if sql == "SELECT COUNT(*) FROM app_users":
            return _Result(scalar=self.bootstrap_count)
        if sql.startswith("INSERT INTO app_users"):
            return _Result(
                row={
                    "id": 1,
                    "username": "admin",
                    "display_name": "Admin",
                    "email": None,
                    "role": "ADMIN",
                    "status": "ACTIVE",
                    "created_at": None,
                    "last_login_at": None,
                }
            )
        if sql.startswith("SELECT id, role, status FROM app_users"):
            return _Result(row=self.target)
        if sql.startswith("SELECT COUNT(*) FROM app_users WHERE role = 'ADMIN'"):
            return _Result(scalar=self.active_admins)
        if sql.startswith("UPDATE app_users SET status"):
            role = str((self.target or {}).get("role", "USER"))
            return _Result(
                row={
                    "id": int((params or {})["user_id"]),
                    "username": "target",
                    "display_name": "Target",
                    "email": None,
                    "role": role,
                    "status": (params or {})["status"],
                    "created_at": None,
                    "last_login_at": None,
                }
            )
        if sql.startswith("UPDATE auth_sessions"):
            return _Result()
        raise AssertionError(f"unexpected SQL: {sql}")


def _scope(session: _AuthSession):
    @contextmanager
    def fake_scope():
        yield session

    return fake_scope


def _sql_names(session: _AuthSession) -> list[str]:
    return [sql for sql, _params in session.statements]


def test_bootstrap_lock_precedes_empty_check_and_insert(monkeypatch) -> None:
    session = _AuthSession(bootstrap_count=0)
    monkeypatch.setattr(auth_service, "session_scope", _scope(session))
    monkeypatch.setattr(auth_service, "_password_hash", lambda _password: "hashed")
    monkeypatch.setattr(auth_service, "audit_log", lambda **_kwargs: None)

    result = auth_service.bootstrap_admin(username="admin", password="Admin1234")

    assert result["role"] == "ADMIN"
    statements = _sql_names(session)
    assert "pg_advisory_xact_lock" in statements[0]
    assert statements[1] == "SELECT COUNT(*) FROM app_users"
    assert statements[2].startswith("INSERT INTO app_users")
    assert session.statements[0][1] == {
        "lock_key": auth_service._ADMIN_CARDINALITY_ADVISORY_LOCK_KEY
    }


def test_bootstrap_nonempty_locks_then_rejects_without_insert(monkeypatch) -> None:
    session = _AuthSession(bootstrap_count=1)
    monkeypatch.setattr(auth_service, "session_scope", _scope(session))

    with pytest.raises(ValueError, match="allowed only when app_users is empty"):
        auth_service.bootstrap_admin(username="admin", password="Admin1234")

    statements = _sql_names(session)
    assert statements == [
        "SELECT pg_advisory_xact_lock(:lock_key)",
        "SELECT COUNT(*) FROM app_users",
    ]
    assert not any(sql.startswith("INSERT INTO app_users") for sql in statements)


def test_self_disable_is_rejected_before_database_access(monkeypatch) -> None:
    def forbidden_scope():
        raise AssertionError("self-disable must fail before opening a transaction")

    monkeypatch.setattr(auth_service, "session_scope", forbidden_scope)
    with pytest.raises(ValueError, match="cannot disable themselves"):
        auth_service.set_user_status(actor_user_id=7, user_id=7, status="DISABLED")


def test_last_active_admin_is_rejected_after_locked_reread(monkeypatch) -> None:
    session = _AuthSession(
        target={"id": 8, "role": "ADMIN", "status": "ACTIVE"},
        active_admins=1,
    )
    monkeypatch.setattr(auth_service, "session_scope", _scope(session))

    with pytest.raises(ValueError, match="last active administrator"):
        auth_service.set_user_status(actor_user_id=7, user_id=8, status="DISABLED")

    statements = _sql_names(session)
    assert "pg_advisory_xact_lock" in statements[0]
    assert statements[1].startswith("SELECT id, role, status FROM app_users")
    assert "FOR UPDATE" in statements[1]
    assert statements[2].startswith("SELECT COUNT(*) FROM app_users")
    assert not any(sql.startswith("UPDATE app_users") for sql in statements)
    assert session.statements[0][1] == {
        "lock_key": auth_service._ADMIN_CARDINALITY_ADVISORY_LOCK_KEY
    }


def test_bootstrap_and_disable_use_same_advisory_lock_key(monkeypatch) -> None:
    bootstrap_session = _AuthSession(bootstrap_count=1)
    monkeypatch.setattr(auth_service, "session_scope", _scope(bootstrap_session))
    with pytest.raises(ValueError):
        auth_service.bootstrap_admin(username="admin", password="Admin1234")

    disable_session = _AuthSession(
        target={"id": 8, "role": "ADMIN", "status": "ACTIVE"},
        active_admins=1,
    )
    monkeypatch.setattr(auth_service, "session_scope", _scope(disable_session))
    with pytest.raises(ValueError):
        auth_service.set_user_status(actor_user_id=7, user_id=8, status="DISABLED")

    bootstrap_lock = bootstrap_session.statements[0]
    disable_lock = disable_session.statements[0]
    assert bootstrap_lock[0] == disable_lock[0] == "SELECT pg_advisory_xact_lock(:lock_key)"
    assert bootstrap_lock[1] == disable_lock[1] == {
        "lock_key": auth_service._ADMIN_CARDINALITY_ADVISORY_LOCK_KEY
    }


def test_disable_missing_target_returns_none_without_count_or_update(monkeypatch) -> None:
    session = _AuthSession(target=None)
    monkeypatch.setattr(auth_service, "session_scope", _scope(session))

    result = auth_service.set_user_status(actor_user_id=7, user_id=999, status="DISABLED")

    assert result is None
    statements = _sql_names(session)
    assert statements[0] == "SELECT pg_advisory_xact_lock(:lock_key)"
    assert statements[1].startswith("SELECT id, role, status FROM app_users")
    assert "FOR UPDATE" in statements[1]
    assert len(statements) == 2


def test_two_active_admins_allow_disabling_other_and_revoke_sessions(monkeypatch) -> None:
    session = _AuthSession(
        target={"id": 8, "role": "ADMIN", "status": "ACTIVE"},
        active_admins=2,
    )
    monkeypatch.setattr(auth_service, "session_scope", _scope(session))
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(auth_service, "audit_log", lambda **kwargs: audits.append(kwargs))

    result = auth_service.set_user_status(actor_user_id=7, user_id=8, status="DISABLED")

    assert result is not None and result["status"] == "DISABLED"
    statements = _sql_names(session)
    assert "pg_advisory_xact_lock" in statements[0]
    assert statements[1].startswith("SELECT id, role, status FROM app_users")
    assert statements[2].startswith("SELECT COUNT(*) FROM app_users")
    assert statements[3].startswith("UPDATE app_users SET status")
    assert statements[4].startswith("UPDATE auth_sessions")
    assert audits == [
        {
            "action": "auth.user.status",
            "actor_user_id": 7,
            "target_user_id": 8,
            "details": {"status": "DISABLED"},
        }
    ]


def test_reenable_keeps_existing_update_path_without_cardinality_lock(monkeypatch) -> None:
    session = _AuthSession(target={"id": 8, "role": "ADMIN", "status": "DISABLED"})
    monkeypatch.setattr(auth_service, "session_scope", _scope(session))
    monkeypatch.setattr(auth_service, "audit_log", lambda **_kwargs: None)

    result = auth_service.set_user_status(actor_user_id=7, user_id=8, status="ACTIVE")

    assert result is not None and result["status"] == "ACTIVE"
    statements = _sql_names(session)
    assert statements == [next(sql for sql in statements if sql.startswith("UPDATE app_users"))]
    assert not any("pg_advisory_xact_lock" in sql for sql in statements)
    assert not any(sql.startswith("UPDATE auth_sessions") for sql in statements)


@pytest.mark.parametrize(
    "message",
    [
        "administrators cannot disable themselves",
        "cannot disable the last active administrator",
    ],
)
def test_admin_status_guard_errors_keep_existing_http_400_contract(monkeypatch, message) -> None:
    def reject_status_change(**_kwargs) -> None:
        raise ValueError(message)

    monkeypatch.setattr(
        auth_service,
        "get_public_user",
        lambda _user_id: {"id": 8, "username": "target", "role": "ADMIN", "status": "ACTIVE"},
    )
    monkeypatch.setattr(auth_service, "require_action_confirmation", lambda **_kwargs: None)
    monkeypatch.setattr(auth_service, "set_user_status", reject_status_change)
    actor = auth_service.CurrentUser(
        id=7,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )

    with pytest.raises(HTTPException) as exc:
        auth_routes.admin_set_user_status_api(
            user_id=8,
            payload=auth_routes.UserStatusRequest(
                status="DISABLED",
                confirm=True,
                confirm_text="target",
            ),
            actor=actor,
        )

    assert exc.value.status_code == 400
    assert exc.value.detail == message


def test_admin_status_route_keeps_confirmation_and_success_paths(monkeypatch) -> None:
    confirmation_calls: list[dict[str, Any]] = []
    status_calls: list[dict[str, Any]] = []
    target = {
        "id": 8,
        "username": "target",
        "display_name": "Target",
        "email": None,
        "role": "ADMIN",
        "status": "ACTIVE",
        "created_at": None,
        "last_login_at": None,
    }
    disabled = {**target, "status": "DISABLED"}
    monkeypatch.setattr(auth_service, "get_public_user", lambda _user_id: target)
    monkeypatch.setattr(
        auth_service,
        "require_action_confirmation",
        lambda **kwargs: confirmation_calls.append(kwargs),
    )
    monkeypatch.setattr(
        auth_service,
        "set_user_status",
        lambda **kwargs: status_calls.append(kwargs) or disabled,
    )
    actor = auth_service.CurrentUser(
        id=7,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )

    response = auth_routes.admin_set_user_status_api(
        user_id=8,
        payload=auth_routes.UserStatusRequest(
            status="DISABLED",
            confirm=True,
            confirm_text="target",
        ),
        actor=actor,
    )

    assert confirmation_calls == [
        {
            "actor_user_id": 7,
            "target_user_id": 8,
            "action": "auth.user.status_update",
            "confirmed": True,
            "confirm_text": "target",
            "expected_text": "target",
            "details": {"status": "DISABLED", "expected_text_type": "username"},
        }
    ]
    assert status_calls == [{"actor_user_id": 7, "user_id": 8, "status": "DISABLED"}]
    assert response["data"] == disabled


def test_admin_status_route_keeps_missing_target_404(monkeypatch) -> None:
    monkeypatch.setattr(auth_service, "get_public_user", lambda _user_id: None)

    actor = auth_service.CurrentUser(
        id=7,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    with pytest.raises(HTTPException) as exc:
        auth_routes.admin_set_user_status_api(
            user_id=999,
            payload=auth_routes.UserStatusRequest(
                status="DISABLED",
                confirm=True,
                confirm_text="missing",
            ),
            actor=actor,
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == "user not found"
