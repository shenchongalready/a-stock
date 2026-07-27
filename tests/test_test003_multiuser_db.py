from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import text

from fastapi import HTTPException

from src.api import auth_routes, config_routes, news_event_routes, operations_routes, stock_routes, system_routes
from src.domain.schemas import (
    EventDrivenWorkflowRequest,
    EventExtractionBackfillRequest,
    EventMarketSignalBackfillRequest,
    EventValidationBackfillRequest,
    PreMarketWorkflowRequest,
    StockAnalysisWorkflowRequest,
)
from src.infrastructure.postgres import postgres_health, session_scope
from src.infrastructure import task_queue
from src.services.ops import config_service
from src.services.data_sync import task_run_service
from src.services.account import account_report_service, account_workspace_service
from src.services.ops import auth_service
from src.services.ops.auth_service import CurrentUser, _password_hash
from src.services.news.news_dedup_service import register_news_object_ref
from src.services.providers.object_storage_service import list_object_access_audits, store_bytes
from src.services.data_sync import task_handlers
from src.services.task_handler_parts import events as task_handler_events
from src.workers import tasks as worker_tasks


pytestmark = pytest.mark.slow


@dataclass(frozen=True)
class TempUsers:
    marker: str
    user_a: int
    user_b: int


@pytest.fixture()
def temp_users() -> Iterator[TempUsers]:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    marker = f"test003_{uuid.uuid4().hex[:12]}"
    usernames = [f"{marker}_a", f"{marker}_b"]
    password_hash = _password_hash("Test003Pass1")
    user_ids: list[int] = []
    with session_scope() as session:
        for username in usernames:
            row = session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :display_name, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": username,
                    "display_name": username,
                    "email": f"{username}@example.test",
                    "password_hash": password_hash,
                },
            ).mappings().one()
            user_ids.append(int(row["id"]))

    try:
        yield TempUsers(marker=marker, user_a=user_ids[0], user_b=user_ids[1])
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM account_trade_reviews WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(
                text(
                    """
                    DELETE FROM account_import_rows
                    WHERE batch_id IN (
                        SELECT id FROM account_import_batches WHERE user_id = ANY(:user_ids)
                    )
                    """
                ),
                {"user_ids": user_ids},
            )
            session.execute(text("DELETE FROM account_import_batches WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM account_trades WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM account_positions WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM account_cash_flows WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM report_documents WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(
                text(
                    """
                    DELETE FROM task_runs
                    WHERE created_by_user_id = ANY(:user_ids)
                       OR idempotency_key LIKE :marker_like
                    """
                ),
                {"user_ids": user_ids, "marker_like": f"{marker}%"},
            )
            session.execute(text("DELETE FROM external_call_audits WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM llm_profiles WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM investment_accounts WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(
                text(
                    """
                    DELETE FROM object_access_audits
                    WHERE actor_user_id = ANY(:user_ids)
                       OR asset_id IN (
                           SELECT id FROM object_assets WHERE metadata->>'test_marker' = :marker
                       )
                    """
                ),
                {"user_ids": user_ids, "marker": marker},
            )
            session.execute(
                text(
                    """
                    DELETE FROM news_object_refs
                    WHERE news_id IN (SELECT id FROM news_articles WHERE source = :marker)
                       OR metadata->>'test_marker' = :marker
                    """
                ),
                {"marker": marker},
            )
            session.execute(
                text(
                    """
                    DELETE FROM user_news_states
                    WHERE user_id = ANY(:user_ids)
                       OR news_id IN (SELECT id FROM news_articles WHERE source = :marker)
                    """
                ),
                {"user_ids": user_ids, "marker": marker},
            )
            session.execute(text("DELETE FROM news_stock_links WHERE news_id IN (SELECT id FROM news_articles WHERE source = :marker)"), {"marker": marker})
            session.execute(text("DELETE FROM news_source_links WHERE news_id IN (SELECT id FROM news_articles WHERE source = :marker)"), {"marker": marker})
            session.execute(text("DELETE FROM news_article_versions WHERE news_id IN (SELECT id FROM news_articles WHERE source = :marker)"), {"marker": marker})
            session.execute(text("DELETE FROM news_articles WHERE source = :marker"), {"marker": marker})
            session.execute(text("DELETE FROM object_assets WHERE metadata->>'test_marker' = :marker"), {"marker": marker})
            session.execute(text("DELETE FROM auth_audit_logs WHERE actor_user_id = ANY(:user_ids) OR target_user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM auth_sessions WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM auth_api_tokens WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM password_reset_codes WHERE user_id = ANY(:user_ids)"), {"user_ids": user_ids})
            session.execute(text("DELETE FROM app_users WHERE id = ANY(:user_ids)"), {"user_ids": user_ids})


def test_llm_profiles_are_strictly_user_scoped_in_database(temp_users: TempUsers) -> None:
    profile_a = config_service.create_llm_profile(
        user_id=temp_users.user_a,
        name=f"{temp_users.marker} A",
        provider="OPENAI",
        provider_kind="OFFICIAL",
        api_key="sk-test003-a",
        model="gpt-test-a",
        is_default=True,
    )
    profile_b = config_service.create_llm_profile(
        user_id=temp_users.user_b,
        name=f"{temp_users.marker} B",
        provider="OPENAI",
        provider_kind="OFFICIAL",
        api_key="sk-test003-b",
        model="gpt-test-b",
        is_default=True,
    )

    assert {row["id"] for row in config_service.list_llm_profiles(temp_users.user_a)} == {profile_a["id"]}
    assert config_service.get_llm_runtime_profile(temp_users.user_a, profile_a["id"])["model"] == "gpt-test-a"
    assert config_service.get_llm_runtime_profile(temp_users.user_a, profile_b["id"]) is None
    with pytest.raises(LookupError):
        config_service.assert_llm_profile_usable(temp_users.user_a, profile_b["id"])

    assert (
        config_service.update_llm_profile(
            user_id=temp_users.user_a,
            profile_id=profile_b["id"],
            name="cross-user mutation",
            provider="OPENAI",
            provider_kind="OFFICIAL",
            api_key="sk-cross",
            model="gpt-cross",
        )
        is None
    )
    assert config_service.set_default_llm_profile(user_id=temp_users.user_a, profile_id=profile_b["id"]) is None
    assert config_service.delete_llm_profile(user_id=temp_users.user_a, profile_id=profile_b["id"]) is False
    assert config_service.get_llm_runtime_profile(temp_users.user_b, profile_b["id"])["model"] == "gpt-test-b"


def test_login_failures_lock_user_and_success_resets_counter(temp_users: TempUsers) -> None:
    username = f"{temp_users.marker}_a"

    with session_scope() as session:
        session.execute(
            text("UPDATE app_users SET failed_login_count = 0, locked_until = NULL WHERE id = :id"),
            {"id": temp_users.user_a},
        )

    for _ in range(auth_service.LOGIN_MAX_FAILED_ATTEMPTS):
        with pytest.raises(ValueError):
            auth_service.login(username_or_email=username, password="WrongPass1")

    with session_scope() as session:
        row = session.execute(
            text(
                """
                SELECT failed_login_count, locked_until, locked_until > now() AS currently_locked
                FROM app_users
                WHERE id = :id
                """
            ),
            {"id": temp_users.user_a},
        ).mappings().one()

    assert row["failed_login_count"] == auth_service.LOGIN_MAX_FAILED_ATTEMPTS
    assert row["locked_until"] is not None
    assert row["currently_locked"] is True

    with pytest.raises(PermissionError):
        auth_service.login(username_or_email=username, password="Test003Pass1")

    with session_scope() as session:
        session.execute(
            text("UPDATE app_users SET locked_until = now() - interval '1 minute' WHERE id = :id"),
            {"id": temp_users.user_a},
        )

    result = auth_service.login(username_or_email=username, password="Test003Pass1")
    assert result["user"]["id"] == temp_users.user_a

    with session_scope() as session:
        reset_row = session.execute(
            text("SELECT failed_login_count, locked_until FROM app_users WHERE id = :id"),
            {"id": temp_users.user_a},
        ).mappings().one()

    assert reset_row["failed_login_count"] == 0
    assert reset_row["locked_until"] is None


def test_session_expiry_revocation_and_touch_refresh_are_enforced(temp_users: TempUsers) -> None:
    username = f"{temp_users.marker}_b"
    login = auth_service.login(username_or_email=username, password="Test003Pass1")
    session_token = login["session_token"]
    session_id = login["session"]["id"]

    with session_scope() as session:
        session.execute(
            text(
                """
                UPDATE auth_sessions
                SET idle_expires_at = now() + interval '5 minutes',
                    absolute_expires_at = now() + interval '10 minutes',
                    last_seen_at = now() - interval '30 minutes',
                    revoked_at = NULL,
                    revoked_reason = NULL
                WHERE id = :session_id
                """
            ),
            {"session_id": session_id},
        )
        before = session.execute(
            text("SELECT idle_expires_at, absolute_expires_at FROM auth_sessions WHERE id = :session_id"),
            {"session_id": session_id},
        ).mappings().one()

    touched_user = auth_service.get_user_by_session_token(session_token, touch=True)
    assert touched_user is not None
    assert touched_user.id == temp_users.user_b

    with session_scope() as session:
        touched = session.execute(
            text("SELECT idle_expires_at, absolute_expires_at, last_seen_at FROM auth_sessions WHERE id = :session_id"),
            {"session_id": session_id},
        ).mappings().one()

    assert touched["idle_expires_at"] > before["idle_expires_at"]
    assert touched["idle_expires_at"] == touched["absolute_expires_at"]
    assert touched["last_seen_at"] is not None

    with session_scope() as session:
        session.execute(
            text(
                """
                UPDATE auth_sessions
                SET idle_expires_at = now() + interval '7 minutes',
                    absolute_expires_at = now() + interval '1 day'
                WHERE id = :session_id
                """
            ),
            {"session_id": session_id},
        )
        no_touch_before = session.execute(
            text("SELECT idle_expires_at FROM auth_sessions WHERE id = :session_id"),
            {"session_id": session_id},
        ).scalar_one()

    assert auth_service.get_user_by_session_token(session_token, touch=False) is not None

    with session_scope() as session:
        no_touch_after = session.execute(
            text("SELECT idle_expires_at FROM auth_sessions WHERE id = :session_id"),
            {"session_id": session_id},
        ).scalar_one()

    assert no_touch_after == no_touch_before

    with session_scope() as session:
        session.execute(
            text(
                """
                UPDATE auth_sessions
                SET idle_expires_at = now() - interval '1 minute',
                    absolute_expires_at = now() + interval '1 day'
                WHERE id = :session_id
                """
            ),
            {"session_id": session_id},
        )
    assert auth_service.get_user_by_session_token(session_token) is None

    with session_scope() as session:
        session.execute(
            text(
                """
                UPDATE auth_sessions
                SET idle_expires_at = now() + interval '1 day',
                    absolute_expires_at = now() - interval '1 minute'
                WHERE id = :session_id
                """
            ),
            {"session_id": session_id},
        )
    assert auth_service.get_user_by_session_token(session_token) is None

    with session_scope() as session:
        session.execute(
            text(
                """
                UPDATE auth_sessions
                SET idle_expires_at = now() + interval '1 day',
                    absolute_expires_at = now() + interval '2 days',
                    revoked_at = now(),
                    revoked_reason = 'test'
                WHERE id = :session_id
                """
            ),
            {"session_id": session_id},
        )
    assert auth_service.get_user_by_session_token(session_token) is None


def test_api_token_expiry_revocation_hashing_and_session_isolation(temp_users: TempUsers) -> None:
    login = auth_service.login(username_or_email=f"{temp_users.marker}_a", password="Test003Pass1")
    session_token = login["session_token"]

    token_row = auth_service.create_api_token(
        user_id=temp_users.user_a,
        name=f"{temp_users.marker} token",
        scopes=["self:read"],
        expires_in_days=1,
    )
    token = token_row["token"]
    token_id = token_row["id"]

    assert token.startswith(auth_service.API_TOKEN_PREFIX)
    assert token_row["scopes"] == ["self:read"]

    listed = auth_service.list_api_tokens(temp_users.user_a)
    listed_token = next(row for row in listed if row["id"] == token_id)
    assert listed_token["scopes"] == ["self:read"]
    assert "token" not in listed_token

    with session_scope() as session:
        stored = session.execute(
            text("SELECT token_hash, last_used_at, revoked_at FROM auth_api_tokens WHERE id = :id"),
            {"id": token_id},
        ).mappings().one()

    assert stored["token_hash"] != token
    assert token not in stored["token_hash"]
    assert stored["last_used_at"] is None
    assert stored["revoked_at"] is None

    token_user = auth_service.get_user_by_api_token(token)
    assert token_user is not None
    assert token_user.id == temp_users.user_a
    assert token_user.api_token_id == token_id
    assert token_user.api_token_scopes == ("self:read",)
    assert auth_service.api_token_allows_request(token_user.api_token_scopes, method="GET", path="/auth/me")
    assert not auth_service.api_token_allows_request(token_user.api_token_scopes, method="POST", path="/auth/logout")
    assert not auth_service.api_token_allows_request(token_user.api_token_scopes, method="GET", path="/admin/users")

    with session_scope() as session:
        last_used_at = session.execute(
            text("SELECT last_used_at FROM auth_api_tokens WHERE id = :id"),
            {"id": token_id},
        ).scalar_one()
    assert last_used_at is not None

    assert auth_service.revoke_api_token(user_id=temp_users.user_b, token_id=token_id) is None
    assert auth_service.get_user_by_api_token(token) is not None

    revoked = auth_service.revoke_api_token(user_id=temp_users.user_a, token_id=token_id)
    assert revoked is not None
    assert revoked["revoked_at"] is not None
    assert auth_service.get_user_by_api_token(token) is None
    assert auth_service.get_user_by_session_token(session_token, touch=False) is not None

    active_token_row = auth_service.create_api_token(
        user_id=temp_users.user_a,
        name=f"{temp_users.marker} active token",
        scopes=None,
        expires_in_days=1,
    )
    active_token = active_token_row["token"]
    assert active_token_row["scopes"] == ["self:read"]
    assert auth_service.logout(session_token=session_token, actor_user_id=temp_users.user_a)
    assert auth_service.get_user_by_session_token(session_token) is None
    assert auth_service.get_user_by_api_token(active_token) is not None

    write_token_row = auth_service.create_api_token(
        user_id=temp_users.user_a,
        name=f"{temp_users.marker} write token",
        scopes=["self:write"],
        expires_in_days=1,
    )
    write_user = auth_service.get_user_by_api_token(write_token_row["token"])
    assert write_user is not None
    assert auth_service.api_token_allows_request(write_user.api_token_scopes, method="POST", path="/auth/logout")
    assert auth_service.api_token_allows_request(write_user.api_token_scopes, method="GET", path="/auth/me")
    assert not auth_service.api_token_allows_request(write_user.api_token_scopes, method="GET", path="/admin/users")

    with pytest.raises(ValueError):
        auth_service.create_api_token(
            user_id=temp_users.user_a,
            name=f"{temp_users.marker} bad scope token",
            scopes=["made:up"],
            expires_in_days=1,
        )

    expired_token_row = auth_service.create_api_token(
        user_id=temp_users.user_a,
        name=f"{temp_users.marker} expired token",
        scopes=["self:read"],
        expires_in_days=1,
    )
    with session_scope() as session:
        session.execute(
            text("UPDATE auth_api_tokens SET expires_at = now() - interval '1 minute' WHERE id = :id"),
            {"id": expired_token_row["id"]},
        )

    assert auth_service.get_user_by_api_token(expired_token_row["token"]) is None


def test_sensitive_routes_require_explicit_confirmation(temp_users: TempUsers) -> None:
    user = CurrentUser(
        id=temp_users.user_a,
        username=f"{temp_users.marker}_a",
        display_name=None,
        email=None,
        role="USER",
        status="ACTIVE",
    )
    admin_actor = CurrentUser(
        id=temp_users.user_a,
        username=f"{temp_users.marker}_a",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )

    with pytest.raises(ValueError):
        auth_service.require_action_confirmation(
            actor_user_id=temp_users.user_a,
            action="test003.sensitive",
            confirmed=False,
        )
    auth_service.require_action_confirmation(
        actor_user_id=temp_users.user_a,
        action="test003.sensitive",
        confirmed=True,
    )
    with pytest.raises(ValueError):
        auth_service.require_action_confirmation(
            actor_user_id=temp_users.user_a,
            action="test003.sensitive_text",
            confirmed=True,
            confirm_text="wrong",
            expected_text=f"{temp_users.marker}_a",
        )
    auth_service.require_action_confirmation(
        actor_user_id=temp_users.user_a,
        action="test003.sensitive_text",
        confirmed=True,
        confirm_text=f"{temp_users.marker}_a",
        expected_text=f"{temp_users.marker}_a",
    )

    with pytest.raises(HTTPException) as missing_token_confirm:
        auth_routes.create_api_token_api(
            auth_routes.ApiTokenCreateRequest(
                name=f"{temp_users.marker} route token",
                scopes=["self:read"],
                expires_in_days=1,
            ),
            user=user,
        )
    assert missing_token_confirm.value.status_code == 400

    token_response = auth_routes.create_api_token_api(
        auth_routes.ApiTokenCreateRequest(
            name=f"{temp_users.marker} route token",
            scopes=["self:read"],
            expires_in_days=1,
            confirm=True,
        ),
        user=user,
    )
    assert token_response["success"] is True
    assert token_response["data"]["token"].startswith(auth_service.API_TOKEN_PREFIX)

    with pytest.raises(HTTPException) as missing_llm_confirm:
        config_routes.create_llm_profile_api(
            config_routes.LLMProfileWriteRequest(
                name=f"{temp_users.marker} route llm",
                provider="OPENAI",
                provider_kind="OFFICIAL",
                api_key="sk-test003-route",
                model="gpt-test003",
            ),
            user=user,
        )
    assert missing_llm_confirm.value.status_code == 400

    llm_response = config_routes.create_llm_profile_api(
        config_routes.LLMProfileWriteRequest(
            name=f"{temp_users.marker} route llm",
            provider="OPENAI",
            provider_kind="OFFICIAL",
            api_key="sk-test003-route",
            model="gpt-test003",
            confirm=True,
        ),
        user=user,
    )
    profile = llm_response["data"]
    assert profile["name"] == f"{temp_users.marker} route llm"

    update_without_secret = config_routes.update_llm_profile_api(
        profile["id"],
        config_routes.LLMProfileWriteRequest(
            name=f"{temp_users.marker} route llm renamed",
            provider="OPENAI",
            provider_kind="OFFICIAL",
            api_key="",
            model="gpt-test003",
            confirm=True,
        ),
        user=user,
    )
    assert update_without_secret["data"]["name"].endswith("renamed")

    with pytest.raises(HTTPException) as missing_update_confirm:
        config_routes.update_llm_profile_api(
            profile["id"],
            config_routes.LLMProfileWriteRequest(
                name=f"{temp_users.marker} route llm renamed",
                provider="OPENAI",
                provider_kind="OFFICIAL",
                api_key="sk-test003-new-secret",
                model="gpt-test003",
            ),
            user=user,
        )
    assert missing_update_confirm.value.status_code == 400

    with pytest.raises(HTTPException) as missing_tushare_confirm:
        config_routes.update_system_tushare_config_api(
            config_routes.TushareConfigUpdateRequest(
                token=None,
                api_url="https://api.tushare.pro",
                rate_per_minute=180,
                min_interval_seconds=0.34,
                parallel_workers=12,
                enabled=True,
            ),
            actor=admin_actor,
        )
    assert missing_tushare_confirm.value.status_code == 400

    with pytest.raises(HTTPException) as wrong_delete_profile_text:
        config_routes.delete_llm_profile_api(
            profile["id"],
            confirm=True,
            confirm_text="wrong-name",
            user=user,
        )
    assert wrong_delete_profile_text.value.status_code == 400

    delete_profile = config_routes.delete_llm_profile_api(
        profile["id"],
        confirm=True,
        confirm_text=f"{temp_users.marker} route llm renamed",
        user=user,
    )
    assert delete_profile["success"] is True

    with pytest.raises(HTTPException) as wrong_reset_text:
        auth_routes.admin_create_password_reset_api(
            auth_routes.PasswordResetCreateRequest(
                user_id=temp_users.user_b,
                expires_in_minutes=30,
                confirm=True,
                confirm_text="wrong-user",
            ),
            actor=admin_actor,
        )
    assert wrong_reset_text.value.status_code == 400

    reset_response = auth_routes.admin_create_password_reset_api(
        auth_routes.PasswordResetCreateRequest(
            user_id=temp_users.user_b,
            expires_in_minutes=30,
            confirm=True,
            confirm_text=f"{temp_users.marker}_b",
        ),
        actor=admin_actor,
    )
    assert reset_response["success"] is True
    assert reset_response["data"]["code"].startswith(auth_service.RESET_PREFIX)


def test_logout_all_revokes_every_session_for_current_user(temp_users: TempUsers) -> None:
    username = f"{temp_users.marker}_a"
    first = auth_service.login(username_or_email=username, password="Test003Pass1")
    second = auth_service.login(username_or_email=username, password="Test003Pass1")

    assert auth_service.get_user_by_session_token(first["session_token"], touch=False) is not None
    assert auth_service.get_user_by_session_token(second["session_token"], touch=False) is not None

    result = auth_service.logout_all_sessions(user_id=temp_users.user_a, actor_user_id=temp_users.user_a)
    assert result["revoked_count"] >= 2
    assert auth_service.get_user_by_session_token(first["session_token"]) is None
    assert auth_service.get_user_by_session_token(second["session_token"]) is None

    with session_scope() as session:
        reasons = session.execute(
            text(
                """
                SELECT DISTINCT revoked_reason
                FROM auth_sessions
                WHERE user_id = :user_id AND id = ANY(:session_ids)
                """
            ),
            {"user_id": temp_users.user_a, "session_ids": [first["session"]["id"], second["session"]["id"]]},
        ).scalars().all()

    assert set(reasons) == {"logout_all"}


def test_disabling_user_revokes_sessions_and_blocks_login(temp_users: TempUsers) -> None:
    username = f"{temp_users.marker}_b"
    first = auth_service.login(username_or_email=username, password="Test003Pass1")
    second = auth_service.login(username_or_email=username, password="Test003Pass1")

    disabled = auth_service.set_user_status(
        actor_user_id=temp_users.user_a,
        user_id=temp_users.user_b,
        status="DISABLED",
    )

    assert disabled is not None
    assert disabled["status"] == "DISABLED"
    assert auth_service.get_user_by_session_token(first["session_token"]) is None
    assert auth_service.get_user_by_session_token(second["session_token"]) is None
    with pytest.raises(PermissionError):
        auth_service.login(username_or_email=username, password="Test003Pass1")

    with session_scope() as session:
        reasons = session.execute(
            text(
                """
                SELECT DISTINCT revoked_reason
                FROM auth_sessions
                WHERE user_id = :user_id AND id = ANY(:session_ids)
                """
            ),
            {"user_id": temp_users.user_b, "session_ids": [first["session"]["id"], second["session"]["id"]]},
        ).scalars().all()

    assert set(reasons) == {"user_disabled"}


def test_password_reset_revokes_old_sessions_and_switches_password(temp_users: TempUsers) -> None:
    username = f"{temp_users.marker}_a"
    first = auth_service.login(username_or_email=username, password="Test003Pass1")
    second = auth_service.login(username_or_email=username, password="Test003Pass1")

    reset = auth_service.create_password_reset_code(
        actor_user_id=temp_users.user_b,
        user_id=temp_users.user_a,
        expires_in_minutes=30,
    )
    result = auth_service.reset_password(reset_code=reset["code"], new_password="NewTest003Pass2")

    assert result["user_id"] == temp_users.user_a
    assert auth_service.get_user_by_session_token(first["session_token"]) is None
    assert auth_service.get_user_by_session_token(second["session_token"]) is None
    with pytest.raises(ValueError):
        auth_service.login(username_or_email=username, password="Test003Pass1")
    new_login = auth_service.login(username_or_email=username, password="NewTest003Pass2")
    assert new_login["user"]["id"] == temp_users.user_a

    with session_scope() as session:
        row = session.execute(
            text(
                """
                SELECT failed_login_count, locked_until
                FROM app_users
                WHERE id = :user_id
                """
            ),
            {"user_id": temp_users.user_a},
        ).mappings().one()
        reasons = session.execute(
            text(
                """
                SELECT DISTINCT revoked_reason
                FROM auth_sessions
                WHERE user_id = :user_id AND id = ANY(:session_ids)
                """
            ),
            {"user_id": temp_users.user_a, "session_ids": [first["session"]["id"], second["session"]["id"]]},
        ).scalars().all()

    assert row["failed_login_count"] == 0
    assert row["locked_until"] is None
    assert set(reasons) == {"password_reset"}


def test_external_audits_and_tasks_filter_by_current_user(temp_users: TempUsers) -> None:
    task_type = f"{temp_users.marker}.llm"
    audit_a = config_service.record_external_call_audit(
        user_id=temp_users.user_a,
        provider="OPENAI",
        profile_id=None,
        task_type=task_type,
        model="gpt-a",
        status="success",
    )
    audit_b = config_service.record_external_call_audit(
        user_id=temp_users.user_b,
        provider="OPENAI",
        profile_id=None,
        task_type=task_type,
        model="gpt-b",
        status="failed",
    )

    user_a_audits = config_service.list_external_call_audits(user_id=temp_users.user_a, task_type=task_type, limit=20)
    admin_audits = config_service.list_external_call_audits(
        user_id=temp_users.user_a,
        task_type=task_type,
        limit=20,
        include_all_users=True,
    )

    assert {row["id"] for row in user_a_audits} == {audit_a["id"]}
    assert {row["id"] for row in admin_audits} >= {audit_a["id"], audit_b["id"]}

    task_a = task_run_service.create_task_run(
        task_type=task_type,
        payload={"marker": temp_users.marker, "owner": "a"},
        created_by_user_id=temp_users.user_a,
    )
    task_b = task_run_service.create_task_run(
        task_type=task_type,
        payload={"marker": temp_users.marker, "owner": "b"},
        created_by_user_id=temp_users.user_b,
    )

    user_a_tasks = task_run_service.list_task_runs(
        task_type=task_type,
        created_by_user_id=temp_users.user_a,
        limit=20,
    )
    user_b_tasks = task_run_service.list_task_runs(
        task_type=task_type,
        created_by_user_id=temp_users.user_b,
        limit=20,
    )

    assert {row["id"] for row in user_a_tasks} == {task_a["id"]}
    assert {row["id"] for row in user_b_tasks} == {task_b["id"]}


def test_task_api_scope_cancel_and_retry_state_machine(
    temp_users: TempUsers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_a = CurrentUser(
        id=temp_users.user_a,
        username=f"{temp_users.marker}_a",
        display_name=f"{temp_users.marker}_a",
        email=f"{temp_users.marker}_a@example.test",
        role="USER",
        status="ACTIVE",
    )
    user_b = CurrentUser(
        id=temp_users.user_b,
        username=f"{temp_users.marker}_b",
        display_name=f"{temp_users.marker}_b",
        email=f"{temp_users.marker}_b@example.test",
        role="USER",
        status="ACTIVE",
    )
    admin = CurrentUser(
        id=temp_users.user_a,
        username=f"{temp_users.marker}_admin",
        display_name=f"{temp_users.marker}_admin",
        email=f"{temp_users.marker}_admin@example.test",
        role="ADMIN",
        status="ACTIVE",
    )
    task_type = f"{temp_users.marker}.task-scope"
    task_a = task_run_service.create_task_run(
        task_type=task_type,
        payload={"marker": temp_users.marker, "owner": "a"},
        created_by_user_id=temp_users.user_a,
    )
    task_b = task_run_service.create_task_run(
        task_type=task_type,
        payload={"marker": temp_users.marker, "owner": "b"},
        created_by_user_id=temp_users.user_b,
    )

    user_a_list = operations_routes.list_tasks_api(
        limit=50,
        status=None,
        task_type=task_type,
        account_id=None,
        user=user_a,
    )["data"]
    user_b_list = operations_routes.list_tasks_api(
        limit=50,
        status=None,
        task_type=task_type,
        account_id=None,
        user=user_b,
    )["data"]
    admin_list = operations_routes.list_tasks_api(
        limit=50,
        status=None,
        task_type=task_type,
        account_id=None,
        user=admin,
    )["data"]

    assert {row["id"] for row in user_a_list} == {task_a["id"]}
    assert {row["id"] for row in user_b_list} == {task_b["id"]}
    assert {row["id"] for row in admin_list} >= {task_a["id"], task_b["id"]}
    assert operations_routes.get_task_api(task_a["id"], user=user_a)["data"]["id"] == task_a["id"]

    with pytest.raises(HTTPException) as cross_get:
        operations_routes.get_task_api(task_b["id"], user=user_a)
    assert cross_get.value.status_code == 404

    with pytest.raises(HTTPException) as cross_cancel:
        operations_routes.cancel_task_api(task_b["id"], user=user_a)
    assert cross_cancel.value.status_code == 404

    cancelled = operations_routes.cancel_task_api(task_a["id"], user=user_a)["data"]
    assert cancelled["id"] == task_a["id"]
    assert cancelled["cancellation_requested"] is True

    retry_type = f"{temp_users.marker}.retry"
    calls = {"count": 0, "delay_ms": None}

    def flaky_handler(task_id: int, payload: dict) -> dict:
        calls["count"] += 1
        raise RuntimeError(f"boom {payload['marker']}")

    monkeypatch.setitem(task_handlers.TASK_HANDLERS, retry_type, flaky_handler)
    monkeypatch.setattr(task_queue, "enqueue_task_run", lambda task_id, delay_ms=0: calls.update({"delay_ms": delay_ms}))

    retry_task = task_run_service.create_task_run(
        task_type=retry_type,
        payload={"marker": temp_users.marker},
        created_by_user_id=temp_users.user_a,
        max_retries=1,
        retry_delay_seconds=7,
    )
    retry_result = worker_tasks.run_task_inline(retry_task["id"])

    assert calls["count"] == 1
    assert calls["delay_ms"] == 7000
    assert retry_result["status"] == "queued"
    assert retry_result["retry_count"] == 1
    assert retry_result["current_stage"] == "retry queued"
    assert retry_result["error_code"] == "RuntimeError"
    assert retry_result["error_summary"].startswith("Task failed unexpectedly. Reference: TASK-ERR-")
    assert temp_users.marker not in retry_result["error_summary"]

    fail_type = f"{temp_users.marker}.fail"

    def failing_handler(task_id: int, payload: dict) -> dict:
        raise ValueError(f"hard fail {payload['marker']}")

    monkeypatch.setitem(task_handlers.TASK_HANDLERS, fail_type, failing_handler)
    fail_task = task_run_service.create_task_run(
        task_type=fail_type,
        payload={"marker": temp_users.marker},
        created_by_user_id=temp_users.user_a,
        max_retries=0,
    )
    fail_result = worker_tasks.run_task_inline(fail_task["id"])

    assert fail_result["status"] == "failed"
    assert fail_result["error_code"] == "ValueError"
    assert fail_result["error_summary"].startswith("Task failed unexpectedly. Reference: TASK-ERR-")
    assert "hard fail" not in fail_result["error_summary"]
    assert temp_users.marker not in fail_result["error_summary"]


def test_event_validation_backfill_async_task_and_worker_cancellation(
    temp_users: TempUsers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(news_event_routes, "enqueue_task_run", lambda task_id: {"queued": True, "task_id": task_id})

    response = news_event_routes.backfill_event_validation_history_async_api(
        EventValidationBackfillRequest(
            days=60,
            limit=150,
            max_symbols=9,
            sync_quotes=False,
            force=True,
            idempotency_key=f"{temp_users.marker}-validation-backfill",
        )
    )

    task = response["data"]["task"]
    assert task["task_type"] == "event.validation_backfill"
    assert task["created_by_user_id"] is None
    assert task["account_id"] is None
    assert task["idempotency_key"] == f"{temp_users.marker}-validation-backfill"
    assert task["payload"] == {
        "days": 60,
        "limit": 150,
        "max_symbols": 9,
        "sync_quotes": False,
        "force": True,
    }

    pre_cancel = task_run_service.create_task_run(
        task_type="infra.smoke",
        payload={"marker": temp_users.marker},
        created_by_user_id=temp_users.user_a,
    )
    task_run_service.request_task_cancellation(pre_cancel["id"])
    pre_cancel_result = worker_tasks.run_task_inline(pre_cancel["id"])
    assert pre_cancel_result["status"] == "cancelled"
    assert pre_cancel_result["result"]["reason"] == "cancelled before start"

    def cancelled_backfill(*args, progress_callback=None, cancel_check=None, **kwargs) -> dict:
        assert kwargs["days"] == 31
        assert kwargs["limit"] == 120
        assert kwargs["max_symbols"] == 4
        assert kwargs["sync_quotes"] is False
        assert kwargs["force"] is True
        if progress_callback is not None:
            progress_callback(1, 2, "validating one impact")
        return {"cancelled": True, "checked": 1, "stage": "during validation"}

    assert (
        task_handlers.get_task_handler("event.validation_backfill")
        is task_handler_events._event_validation_backfill_task
    )
    monkeypatch.setattr(task_handler_events, "backfill_event_validation_history", cancelled_backfill)
    running_cancel = task_run_service.create_task_run(
        task_type="event.validation_backfill",
        payload={
            "days": 31,
            "limit": 120,
            "max_symbols": 4,
            "sync_quotes": False,
            "force": True,
        },
        created_by_user_id=temp_users.user_a,
    )
    running_cancel_result = worker_tasks.run_task_inline(running_cancel["id"])

    assert running_cancel_result["status"] == "cancelled"
    assert running_cancel_result["current_stage"] == "cancelled"
    assert running_cancel_result["progress_current"] == 1
    assert running_cancel_result["progress_total"] == 2
    assert running_cancel_result["result"]["cancelled"] is True
    assert running_cancel_result["result"]["checked"] == 1


def test_event_extraction_backfill_async_task_payload(
    temp_users: TempUsers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(news_event_routes, "enqueue_task_run", lambda task_id: {"queued": True, "task_id": task_id})
    key = f"{temp_users.marker}-event-extraction-backfill"
    try:
        response = news_event_routes.backfill_event_extraction_history_async_api(
            EventExtractionBackfillRequest(
                sources=["cninfo", "eastmoney_stock"],
                start_date="2023-05-26",
                end_date="2026-06-10",
                limit=8000,
                batch_size=800,
                workers=12,
                run_until_empty=True,
                max_rounds=300,
                idempotency_key=key,
            )
        )

        task = response["data"]["task"]
        assert task["task_type"] == "event.extraction_backfill"
        assert task["created_by_user_id"] is None
        assert task["account_id"] is None
        assert task["idempotency_key"] == key
        assert task["payload"] == {
            "sources": ["cninfo", "eastmoney_stock"],
            "start_date": "2023-05-26",
            "end_date": "2026-06-10",
            "limit": 8000,
            "batch_size": 800,
            "workers": 12,
            "run_until_empty": True,
            "max_rounds": 300,
        }
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM task_runs WHERE idempotency_key = :key"), {"key": key})


def test_async_dispatch_failure_marks_task_failed_and_returns_503(
    temp_users: TempUsers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # DM-3 Phase 2c: POST /tasks (operations_routes.enqueue_task_api) was pruned in Phase 2; this test's
    # user-dispatch half — the sole consumer of TaskRunEnqueueRequest — is retired with it. The live
    # event-validation async dispatch-failure path stays covered below.
    def fail_dispatch(task_id: int, delay_ms: int = 0) -> dict:
        raise RuntimeError("redis unavailable for dispatch")

    monkeypatch.setattr(news_event_routes, "enqueue_task_run", fail_dispatch)
    system_key = f"{temp_users.marker}-dispatch-event-validation"
    try:
        with pytest.raises(HTTPException) as system_dispatch:
            news_event_routes.backfill_event_validation_history_async_api(
                EventValidationBackfillRequest(
                    days=60,
                    limit=150,
                    max_symbols=9,
                    sync_quotes=False,
                    force=True,
                    idempotency_key=system_key,
                )
            )
        assert system_dispatch.value.status_code == 503
        system_task = task_run_service.get_task_run_by_idempotency_key(system_key)
        assert system_task is not None
        assert system_task["status"] == "failed"
        assert system_task["created_by_user_id"] is None
        assert system_task["account_id"] is None
        assert system_task["error_code"] == "DISPATCH_FAILED"
        assert system_task["error_summary"] == "Task dispatch failed. Please retry later."
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM task_runs WHERE idempotency_key = :key"), {"key": system_key})


def test_async_report_tasks_bind_current_user_account_and_llm_profile(
    temp_users: TempUsers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(operations_routes, "enqueue_task_run", lambda task_id: {"queued": True, "task_id": task_id})
    monkeypatch.setattr(stock_routes, "enqueue_task_run", lambda task_id: {"queued": True, "task_id": task_id})

    user = CurrentUser(
        id=temp_users.user_a,
        username=f"{temp_users.marker}_a",
        display_name=f"{temp_users.marker}_a",
        email=f"{temp_users.marker}_a@example.test",
        role="USER",
        status="ACTIVE",
    )
    account = account_workspace_service.create_account(
        temp_users.user_a,
        {
            "broker_name": "Test Broker",
            "account_name": f"{temp_users.marker} task account",
            "account_no_masked": "***task",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )
    profile_a = config_service.create_llm_profile(
        user_id=temp_users.user_a,
        name=f"{temp_users.marker} task profile A",
        provider="OPENAI",
        provider_kind="OFFICIAL",
        api_key="sk-test003-task-a",
        model="gpt-test-task-a",
        is_default=True,
    )
    profile_b = config_service.create_llm_profile(
        user_id=temp_users.user_b,
        name=f"{temp_users.marker} task profile B",
        provider="OPENAI",
        provider_kind="OFFICIAL",
        api_key="sk-test003-task-b",
        model="gpt-test-task-b",
        is_default=True,
    )

    with pytest.raises(HTTPException) as cross_profile:
        operations_routes.generate_premarket_report_async_api(
            PreMarketWorkflowRequest(
                account_id=account["id"],
                llm_profile_id=profile_b["id"],
                skip_llm=True,
                idempotency_key=f"{temp_users.marker}-cross-profile",
            ),
            user=user,
        )
    assert cross_profile.value.status_code == 404

    premarket = operations_routes.generate_premarket_report_async_api(
        PreMarketWorkflowRequest(
            account_id=account["id"],
            llm_profile_id=profile_a["id"],
            skip_llm=True,
            skip_notify=True,
            idempotency_key=f"{temp_users.marker}-premarket",
        ),
        user=user,
    )
    premarket_task = premarket["data"]["task"]
    assert premarket_task["created_by_user_id"] == temp_users.user_a
    assert premarket_task["account_id"] == account["id"]
    assert premarket_task["idempotency_key"] == f"user:{temp_users.user_a}:{temp_users.marker}-premarket"
    assert premarket_task["payload"]["user_id"] == temp_users.user_a
    assert premarket_task["payload"]["family_id"] is None
    assert premarket_task["payload"]["account_id"] == account["id"]
    assert premarket_task["payload"]["llm_profile_id"] == profile_a["id"]
    assert premarket_task["payload"]["skip_llm"] is True
    assert premarket_task["payload"]["skip_notify"] is True

    stock = stock_routes.analyze_stock_async_api(
        "000630.SZ",
        StockAnalysisWorkflowRequest(
            ts_code="999999.SH",
            account_id=account["id"],
            llm_profile_id=profile_a["id"],
            skip_llm=True,
            idempotency_key=f"{temp_users.marker}-stock",
        ),
        user=user,
    )
    stock_task = stock["data"]["task"]
    assert stock_task["created_by_user_id"] == temp_users.user_a
    assert stock_task["account_id"] == account["id"]
    assert stock_task["idempotency_key"] == f"user:{temp_users.user_a}:{temp_users.marker}-stock"
    assert stock_task["payload"]["ts_code"] == "000630.SZ"
    assert stock_task["payload"]["user_id"] == temp_users.user_a
    assert stock_task["payload"]["family_id"] == temp_users.user_a
    assert stock_task["payload"]["account_id"] == account["id"]
    assert stock_task["payload"]["llm_profile_id"] == profile_a["id"]
    assert stock_task["payload"]["skip_llm"] is True


def test_event_driven_async_task_rejects_legacy_scope_and_binds_current_account(
    temp_users: TempUsers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(news_event_routes, "enqueue_task_run", lambda task_id: {"queued": True, "task_id": task_id})

    user = CurrentUser(
        id=temp_users.user_a,
        username=f"{temp_users.marker}_a",
        display_name=f"{temp_users.marker}_a",
        email=f"{temp_users.marker}_a@example.test",
        role="USER",
        status="ACTIVE",
    )
    account_a = account_workspace_service.create_account(
        temp_users.user_a,
        {
            "broker_name": "Test Broker",
            "account_name": f"{temp_users.marker} event account A",
            "account_no_masked": "***event-a",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )
    account_b = account_workspace_service.create_account(
        temp_users.user_b,
        {
            "broker_name": "Test Broker",
            "account_name": f"{temp_users.marker} event account B",
            "account_no_masked": "***event-b",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )

    with pytest.raises(HTTPException) as legacy_family:
        news_event_routes.event_driven_report_async_api(
            EventDrivenWorkflowRequest(family_id=temp_users.user_a),
            user=user,
        )
    assert legacy_family.value.status_code == 410

    with pytest.raises(HTTPException) as legacy_portfolio:
        news_event_routes.event_driven_report_async_api(
            EventDrivenWorkflowRequest(portfolio_id=123),
            user=user,
        )
    assert legacy_portfolio.value.status_code == 410

    with pytest.raises(HTTPException) as cross_account:
        news_event_routes.event_driven_report_async_api(
            EventDrivenWorkflowRequest(account_id=account_b["id"]),
            user=user,
        )
    assert cross_account.value.status_code == 404

    response = news_event_routes.event_driven_report_async_api(
        EventDrivenWorkflowRequest(
            account_id=account_a["id"],
            sources=["eastmoney", "cninfo"],
            limit_per_source=7,
            news_limit=17,
            write_report=False,
            include_market_signals=False,
            validate_market=False,
            idempotency_key=f"{temp_users.marker}-event-driven",
        ),
        user=user,
    )

    task = response["data"]["task"]
    assert task["task_type"] == "report.event_driven"
    assert task["created_by_user_id"] == temp_users.user_a
    assert task["account_id"] == account_a["id"]
    assert task["idempotency_key"] == f"{temp_users.marker}-event-driven"
    assert task["payload"]["sources"] == ["eastmoney", "cninfo"]
    assert task["payload"]["limit_per_source"] == 7
    assert task["payload"]["news_limit"] == 17
    assert task["payload"]["write_report"] is False
    assert task["payload"]["family_id"] is None
    assert task["payload"]["user_id"] == temp_users.user_a
    assert task["payload"]["account_id"] == account_a["id"]
    assert task["payload"]["portfolio_id"] is None
    assert task["payload"]["include_market_signals"] is False
    assert task["payload"]["validate_market"] is False


def test_event_market_signal_backfill_async_rejects_legacy_scope_and_binds_current_account(
    temp_users: TempUsers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(news_event_routes, "enqueue_task_run", lambda task_id: {"queued": True, "task_id": task_id})

    user = CurrentUser(
        id=temp_users.user_a,
        username=f"{temp_users.marker}_a",
        display_name=f"{temp_users.marker}_a",
        email=f"{temp_users.marker}_a@example.test",
        role="USER",
        status="ACTIVE",
    )
    account_a = account_workspace_service.create_account(
        temp_users.user_a,
        {
            "broker_name": "Test Broker",
            "account_name": f"{temp_users.marker} signal account A",
            "account_no_masked": "***signal-a",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )
    account_b = account_workspace_service.create_account(
        temp_users.user_b,
        {
            "broker_name": "Test Broker",
            "account_name": f"{temp_users.marker} signal account B",
            "account_no_masked": "***signal-b",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )

    with pytest.raises(HTTPException) as legacy_family:
        news_event_routes.backfill_historical_market_signals_async_api(
            EventMarketSignalBackfillRequest(family_id=temp_users.user_a),
            user=user,
        )
    assert legacy_family.value.status_code == 410

    with pytest.raises(HTTPException) as legacy_portfolio:
        news_event_routes.backfill_historical_market_signals_async_api(
            EventMarketSignalBackfillRequest(portfolio_id=123),
            user=user,
        )
    assert legacy_portfolio.value.status_code == 410

    with pytest.raises(HTTPException) as cross_account:
        news_event_routes.backfill_historical_market_signals_async_api(
            EventMarketSignalBackfillRequest(account_id=account_b["id"]),
            user=user,
        )
    assert cross_account.value.status_code == 404

    response = news_event_routes.backfill_historical_market_signals_async_api(
        EventMarketSignalBackfillRequest(
            days=30,
            account_id=account_a["id"],
            ts_codes=[" 000630.sz ", "600000.SH"],
            include_hot=False,
            include_dragon_tiger=True,
            include_moneyflow=False,
            limit=80,
            max_symbols=12,
            validate_market=False,
            idempotency_key=f"{temp_users.marker}-signal-backfill",
        ),
        user=user,
    )

    task = response["data"]["task"]
    assert task["task_type"] == "event.market_signal_backfill"
    assert task["created_by_user_id"] == temp_users.user_a
    assert task["account_id"] == account_a["id"]
    assert task["idempotency_key"] == f"{temp_users.marker}-signal-backfill"
    assert task["payload"]["days"] == 30
    assert task["payload"]["family_id"] is None
    assert task["payload"]["user_id"] == temp_users.user_a
    assert task["payload"]["account_id"] == account_a["id"]
    assert task["payload"]["portfolio_id"] is None
    assert task["payload"]["ts_codes"] == ["000630.SZ", "600000.SH"]
    assert task["payload"]["include_hot"] is False
    assert task["payload"]["include_dragon_tiger"] is True
    assert task["payload"]["include_moneyflow"] is False
    assert task["payload"]["limit"] == 80
    assert task["payload"]["max_symbols"] == 12
    assert task["payload"]["validate_market"] is False


def test_object_asset_content_api_enforces_user_and_public_evidence_boundaries(
    temp_users: TempUsers,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.config.settings import settings

    monkeypatch.setattr(settings, "object_storage_backend", "local")
    monkeypatch.setattr(settings, "object_storage_local_root", tmp_path / "objects")
    marker = temp_users.marker
    user = CurrentUser(
        id=temp_users.user_a,
        username=f"{marker}_a",
        display_name=f"{marker}_a",
        email=f"{marker}_a@example.test",
        role="USER",
        status="ACTIVE",
    )
    admin = CurrentUser(
        id=temp_users.user_a,
        username=f"{marker}_admin",
        display_name=f"{marker}_admin",
        email=f"{marker}_admin@example.test",
        role="ADMIN",
        status="ACTIVE",
    )

    owned_report = store_bytes(
        b"# owned report",
        object_type="report_markdown",
        filename="owned.md",
        content_type="text/markdown",
        metadata={"test_marker": marker, "user_id": temp_users.user_a},
        owner_user_id=temp_users.user_a,
    )
    other_report = store_bytes(
        b"# other report",
        object_type="report_markdown",
        filename="other.md",
        content_type="text/markdown",
        metadata={"test_marker": marker, "user_id": temp_users.user_b},
        owner_user_id=temp_users.user_b,
    )
    snapshot = store_bytes(
        b"<html><body>snapshot</body></html>",
        object_type="web_snapshot_html",
        filename="snapshot.html",
        content_type="text/html; charset=utf-8",
        metadata={"test_marker": marker},
    )
    announcement_pdf = store_bytes(
        b"%PDF-1.4\n% announcement",
        object_type="announcement_pdf",
        filename="announcement.pdf",
        content_type="application/pdf",
        metadata={"test_marker": marker},
    )
    research_pdf = store_bytes(
        b"%PDF-1.4\n% research",
        object_type="research_pdf",
        filename="research.pdf",
        content_type="application/pdf",
        metadata={"test_marker": marker},
    )
    raw_json = store_bytes(
        b'{"raw": true}',
        object_type="raw_news_json",
        filename="raw.json",
        content_type="application/json",
        metadata={"test_marker": marker},
    )

    owned_response = system_routes.user_object_asset_content(int(owned_report["id"]), user=user)
    assert owned_response.status_code == 200
    assert owned_response.body == b"# owned report"
    assert owned_response.headers["x-content-type-options"] == "nosniff"

    snapshot_response = system_routes.user_object_asset_content(int(snapshot["id"]), user=user)
    assert snapshot_response.status_code == 200
    assert snapshot_response.body == b"<html><body>snapshot</body></html>"
    assert "sandbox" in snapshot_response.headers["content-security-policy"]
    assert snapshot_response.headers["x-content-type-options"] == "nosniff"

    announcement_response = system_routes.user_object_asset_content(int(announcement_pdf["id"]), user=user)
    research_response = system_routes.user_object_asset_content(int(research_pdf["id"]), user=user)
    assert announcement_response.status_code == 200
    assert announcement_response.media_type == "application/pdf"
    assert research_response.status_code == 200
    assert research_response.media_type == "application/pdf"

    with pytest.raises(HTTPException) as other_denied:
        system_routes.user_object_asset_content(int(other_report["id"]), user=user)
    assert other_denied.value.status_code == 403

    with pytest.raises(HTTPException) as raw_denied:
        system_routes.user_object_asset_content(int(raw_json["id"]), user=user)
    assert raw_denied.value.status_code == 403

    admin_response = system_routes.admin_object_asset_content(int(raw_json["id"]), user=admin)
    assert admin_response.status_code == 200
    assert admin_response.body == b'{"raw": true}'

    audits = list_object_access_audits(actor_user_id=temp_users.user_a, limit=50)
    audit_results = {(row["asset_id"], row["result"]) for row in audits["items"]}
    assert (owned_report["id"], "OK") in audit_results
    assert (snapshot["id"], "OK") in audit_results
    assert (other_report["id"], "DENIED") in audit_results
    assert (raw_json["id"], "DENIED") in audit_results
    assert (raw_json["id"], "OK") in audit_results


def test_news_search_state_and_evidence_api_are_user_scoped(
    temp_users: TempUsers,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.config.settings import settings

    monkeypatch.setattr(settings, "object_storage_backend", "local")
    monkeypatch.setattr(settings, "object_storage_local_root", tmp_path / "objects")
    marker = temp_users.marker
    user_a = CurrentUser(
        id=temp_users.user_a,
        username=f"{marker}_a",
        display_name=f"{marker}_a",
        email=f"{marker}_a@example.test",
        role="USER",
        status="ACTIVE",
    )
    user_b = CurrentUser(
        id=temp_users.user_b,
        username=f"{marker}_b",
        display_name=f"{marker}_b",
        email=f"{marker}_b@example.test",
        role="USER",
        status="ACTIVE",
    )

    with session_scope() as session:
        news_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO news_articles (
                        legacy_news_id, title, summary, content, source, published_at,
                        news_type, sentiment, impact_level, credibility_score,
                        source_status, revision
                    )
                    VALUES (
                        :legacy_news_id, :title, :summary, :content, :source, now(),
                        'stock', 'POSITIVE', 'HIGH', 0.9000, 'ACTIVE', 1
                    )
                    RETURNING id
                    """
                ),
                {
                    "legacy_news_id": 920000000 + temp_users.user_a,
                    "title": f"{marker} 搜索状态隔离",
                    "summary": f"{marker} 订单增长",
                    "content": f"{marker} 正文 000630.SZ",
                    "source": marker,
                },
            ).scalar_one()
        )
        session.execute(
            text(
                """
                INSERT INTO news_stock_links (
                    news_id, ts_code, stock_name, relation_type, match_method, confidence
                )
                VALUES (:news_id, '000630.SZ', '铜陵有色', 'mentioned', 'test003', 0.9500)
                """
            ),
            {"news_id": news_id},
        )
        session.execute(
            text(
                """
                INSERT INTO news_source_links (news_id, source, url, url_hash, source_status)
                VALUES (:news_id, :source, :url, :source, 'ACTIVE')
                """
            ),
            {"news_id": news_id, "source": marker, "url": f"https://example.test/{marker}"},
        )

    snapshot = store_bytes(
        f"<html><body>{marker} snapshot</body></html>".encode("utf-8"),
        object_type="web_snapshot_html",
        filename="snapshot.html",
        content_type="text/html; charset=utf-8",
        metadata={"test_marker": marker},
    )
    raw_json = store_bytes(
        f'{{"marker":"{marker}"}}'.encode("utf-8"),
        object_type="raw_news_json",
        filename="raw.json",
        content_type="application/json",
        metadata={"test_marker": marker},
    )
    register_news_object_ref(
        news_id=news_id,
        asset_id=int(snapshot["id"]),
        object_type="web_snapshot",
        object_path=snapshot["object_path"],
        storage_backend=snapshot["storage_backend"],
        content_hash=snapshot["content_hash"],
        byte_size=snapshot["byte_size"],
        metadata={"test_marker": marker},
    )
    register_news_object_ref(
        news_id=news_id,
        asset_id=int(raw_json["id"]),
        object_type="raw_json",
        object_path=raw_json["object_path"],
        storage_backend=raw_json["storage_backend"],
        content_hash=raw_json["content_hash"],
        byte_size=raw_json["byte_size"],
        metadata={"test_marker": marker},
    )

    updated = news_event_routes.update_news_state_api(
        news_id,
        news_event_routes.NewsStateUpdateRequest(
            read=True,
            bookmarked=True,
            hidden=True,
            note="用户A已处理",
        ),
        user=user_a,
    )
    assert updated["data"]["user_id"] == temp_users.user_a
    assert updated["data"]["news_id"] == news_id
    assert updated["data"]["bookmarked"] is True
    assert updated["data"]["hidden"] is True
    assert updated["data"]["note"] == "用户A已处理"

    search_kwargs = {
        "q": None,
        "cursor": None,
        "limit": 10,
        "source": marker,
        "sentiment": None,
        "impact_level": None,
        "ts_code": None,
        "news_type": None,
    }
    hidden_for_a = news_event_routes.search_news_api(**search_kwargs, include_hidden=False, user=user_a)["data"]
    visible_for_b = news_event_routes.search_news_api(**search_kwargs, include_hidden=False, user=user_b)["data"]
    with_hidden_for_a = news_event_routes.search_news_api(**search_kwargs, include_hidden=True, user=user_a)["data"]

    assert news_id not in {row["postgres_news_id"] for row in hidden_for_a["items"]}
    assert news_id in {row["postgres_news_id"] for row in visible_for_b["items"]}
    b_row = next(row for row in visible_for_b["items"] if row["postgres_news_id"] == news_id)
    assert b_row["hidden"] is False
    assert b_row["bookmarked"] is False
    assert b_row["user_note"] is None
    assert [ref["object_type"] for ref in b_row["evidence_refs"]] == ["web_snapshot"]
    assert b_row["evidence_refs"][0]["asset_id"] == snapshot["id"]

    a_row = next(row for row in with_hidden_for_a["items"] if row["postgres_news_id"] == news_id)
    assert a_row["hidden"] is True
    assert a_row["bookmarked"] is True
    assert a_row["user_note"] == "用户A已处理"
    assert [ref["object_type"] for ref in a_row["evidence_refs"]] == ["web_snapshot"]

    refs = news_event_routes.list_news_object_refs_api(news_id, limit=10, user=user_b)["data"]
    assert [ref["object_type"] for ref in refs["items"]] == ["web_snapshot"]
    assert refs["items"][0]["asset_id"] == snapshot["id"]
    assert raw_json["id"] not in {ref["asset_id"] for ref in refs["items"]}


def test_accounts_and_reports_do_not_cross_user_boundaries(temp_users: TempUsers) -> None:
    account_a = account_workspace_service.create_account(
        temp_users.user_a,
        {
            "broker_name": "Test Broker",
            "account_name": f"{temp_users.marker} A",
            "account_no_masked": "***001",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )
    account_b = account_workspace_service.create_account(
        temp_users.user_b,
        {
            "broker_name": "Test Broker",
            "account_name": f"{temp_users.marker} B",
            "account_no_masked": "***002",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )

    assert {row["id"] for row in account_workspace_service.list_accounts(temp_users.user_a)} == {account_a["id"]}
    with pytest.raises(LookupError):
        account_workspace_service.assert_account_owned(temp_users.user_a, account_b["id"])
    with pytest.raises(LookupError):
        account_workspace_service.update_account(temp_users.user_a, account_b["id"], {"account_name": "cross-user"})

    with session_scope() as session:
        report_a = session.execute(
            text(
                """
                INSERT INTO report_documents (user_id, account_id, report_type, title, content_markdown, status)
                VALUES (:user_id, :account_id, :report_type, :title, '# A', 'READY')
                RETURNING id
                """
            ),
            {
                "user_id": temp_users.user_a,
                "account_id": account_a["id"],
                "report_type": temp_users.marker,
                "title": f"{temp_users.marker} A report",
            },
        ).mappings().one()
        report_b = session.execute(
            text(
                """
                INSERT INTO report_documents (user_id, account_id, report_type, title, content_markdown, status)
                VALUES (:user_id, :account_id, :report_type, :title, '# B', 'READY')
                RETURNING id
                """
            ),
            {
                "user_id": temp_users.user_b,
                "account_id": account_b["id"],
                "report_type": temp_users.marker,
                "title": f"{temp_users.marker} B report",
            },
        ).mappings().one()

    user_a_reports = account_report_service.list_user_reports(
        temp_users.user_a,
        report_type=temp_users.marker,
        limit=20,
    )

    assert {row["id"] for row in user_a_reports} == {report_a["id"]}
    assert account_report_service.get_user_report(temp_users.user_a, report_b["id"]) is None
    assert account_report_service.mark_user_report_status(temp_users.user_a, report_b["id"], "ARCHIVED") is None
    assert account_report_service.get_user_report(temp_users.user_b, report_b["id"])["status"] == "READY"
