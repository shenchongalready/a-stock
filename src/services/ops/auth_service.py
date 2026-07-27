from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Lock
from typing import Any

from sqlalchemy import text as _sql

from src.config.domain_env import env_int
from src.config.settings import settings
from src.infrastructure.postgres import session_scope


AUTH_COOKIE_NAME = "a_stock_session"
CSRF_COOKIE_NAME = "a_stock_csrf"
CSRF_HEADER_NAME = "x-csrf-token"
USER_ROLES = {"USER", "ADMIN"}
USER_STATUSES = {"ACTIVE", "DISABLED"}
API_TOKEN_ALLOWED_SCOPES = {"self:read", "self:write", "admin:*", "*"}
API_TOKEN_PREFIX = "ast_"
INVITE_PREFIX = "inv_"
RESET_PREFIX = "rst_"
SESSION_IDLE_HOURS = 12
SESSION_ABSOLUTE_DAYS = 14
# PERF-AUDIT ⑤a：idle touch 写节流——last_seen_at 在最近此秒数内则跳过 UPDATE(M≪idle 12h、活跃会话不误过期)。
SESSION_TOUCH_THROTTLE_SECONDS = env_int("SESSION_TOUCH_THROTTLE_SECONDS", 60)
PASSWORD_MIN_LENGTH = 8
LOGIN_MAX_FAILED_ATTEMPTS = 5
LOGIN_LOCK_MINUTES = 15
AUTH_STATUS_CACHE_TTL_SECONDS = 30.0
# Stable project-local namespace for every transaction that can change the
# cardinality of ACTIVE administrators.  Bootstrap and admin disable share the
# same lock so their read-check-write sequences cannot interleave.
_ADMIN_CARDINALITY_ADVISORY_LOCK_KEY = 71_824_232_760_139

_AUTH_STATUS_CACHE: tuple[float, bool, dict[str, Any]] | None = None
_AUTH_STATUS_CACHE_LOCK = Lock()


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    display_name: str | None
    email: str | None
    role: str
    status: str
    api_token_id: int | None = None
    api_token_scopes: tuple[str, ...] = ()

    @property
    def is_admin(self) -> bool:
        return self.role == "ADMIN"


def auth_enabled() -> bool:
    # ST-4(修复车D):安全开关收进 settings 单一读点(启动读定·鉴权开关不应运行中翻转),
    # 取代 ST-5 的 runtime_env 调用时读;非法/空值 pydantic 启动即炸(优于 env_flag 静默 False=关鉴权)
    return bool(settings.auth_enabled)


def invalidate_auth_status_cache() -> None:
    global _AUTH_STATUS_CACHE
    with _AUTH_STATUS_CACHE_LOCK:
        _AUTH_STATUS_CACHE = None


def _lock_admin_cardinality(session: Any) -> None:
    """Serialize ACTIVE-admin cardinality changes for the current transaction."""
    session.execute(
        _sql("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": _ADMIN_CARDINALITY_ADVISORY_LOCK_KEY},
    )


def utcnow() -> datetime:
    return datetime.now(UTC)


def _hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _password_hash(password: str, *, iterations: int = 260_000) -> str:
    salt = secrets.token_urlsafe(18)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        salt,
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def _verify_password(password: str, encoded: str | None) -> bool:
    if not encoded:
        return False
    try:
        algorithm, iterations_raw, salt, digest_raw = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_raw)
        expected = base64.urlsafe_b64decode(digest_raw.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
        return hmac.compare_digest(actual, expected)
    except Exception:  # noqa: BLE001
        return False


def _validate_password(password: str) -> None:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"password must be at least {PASSWORD_MIN_LENGTH} characters")
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        raise ValueError("password must contain letters and digits")


def _normalize_email(email: str | None) -> str | None:
    value = (email or "").strip().lower()
    return value or None


def _normalize_username(username: str) -> str:
    value = username.strip()
    if len(value) < 3:
        raise ValueError("username must be at least 3 characters")
    return value


def _row_to_user(row: Any) -> CurrentUser:
    return CurrentUser(
        id=int(row["id"]),
        username=str(row["username"]),
        display_name=row.get("display_name"),
        email=row.get("email"),
        role=str(row["role"]),
        status=str(row["status"]),
        api_token_id=int(row["token_id"]) if row.get("token_id") is not None else None,
        api_token_scopes=tuple(row.get("scopes") or ()),
    )


def _public_user(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row.get("display_name"),
        "email": row.get("email"),
        "role": row["role"],
        "status": row["status"],
        "created_at": row.get("created_at"),
        "last_login_at": row.get("last_login_at"),
    }


def _normalize_api_token_scopes(scopes: list[str] | None) -> list[str]:
    normalized = sorted({str(scope).strip() for scope in (scopes or ["self:read"]) if str(scope).strip()})
    if not normalized:
        normalized = ["self:read"]
    unknown = [scope for scope in normalized if scope not in API_TOKEN_ALLOWED_SCOPES]
    if unknown:
        raise ValueError(f"unsupported api token scope: {', '.join(unknown)}")
    return normalized


def api_token_allows_request(scopes: tuple[str, ...] | list[str], *, method: str, path: str) -> bool:
    scope_set = set(scopes or ())
    if "*" in scope_set:
        return True
    if path.startswith("/admin/"):
        return "admin:*" in scope_set
    if method.upper() in {"GET", "HEAD", "OPTIONS"}:
        return bool(scope_set & {"self:read", "self:write", "admin:*"})
    return bool(scope_set & {"self:write", "admin:*"})


def require_action_confirmation(
    *,
    actor_user_id: int,
    action: str,
    confirmed: bool,
    target_user_id: int | None = None,
    confirm_text: str | None = None,
    expected_text: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    text_required = expected_text is not None
    text_matched = (confirm_text or "").strip() == str(expected_text).strip() if text_required else True
    ok = bool(confirmed and text_matched)
    audit_log(
        action=f"{action}.confirm",
        actor_user_id=actor_user_id,
        target_user_id=target_user_id if target_user_id is not None else actor_user_id,
        result="OK" if ok else "DENIED",
        details={
            **(details or {}),
            "confirmed": bool(confirmed),
            "confirm_text_required": text_required,
            "confirm_text_matched": text_matched,
        },
    )
    if not confirmed:
        raise ValueError("explicit confirmation required")
    if text_required and not text_matched:
        raise ValueError("confirmation text mismatch")


def audit_log(
    *,
    action: str,
    actor_user_id: int | None = None,
    target_user_id: int | None = None,
    result: str = "OK",
    ip_address: str | None = None,
    user_agent: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    with session_scope() as session:
        session.execute(
            _sql(
                """
                INSERT INTO auth_audit_logs
                    (actor_user_id, target_user_id, action, result, ip_address, user_agent, details)
                VALUES
                    (:actor_user_id, :target_user_id, :action, :result, :ip_address, :user_agent, CAST(:details AS jsonb))
                """
            ),
            {
                "actor_user_id": actor_user_id,
                "target_user_id": target_user_id,
                "action": action,
                "result": result,
                "ip_address": ip_address,
                "user_agent": user_agent,
                "details": json.dumps(details or {}, ensure_ascii=False),
            },
        )


def _load_auth_status(enabled: bool) -> dict[str, Any]:
    with session_scope() as session:
        users = int(session.execute(_sql("SELECT COUNT(*) FROM app_users")).scalar_one())
        active_users = int(
            session.execute(_sql("SELECT COUNT(*) FROM app_users WHERE status = 'ACTIVE'")).scalar_one()
        )
        admins = int(
            session.execute(
                _sql("SELECT COUNT(*) FROM app_users WHERE role = 'ADMIN' AND status = 'ACTIVE'")
            ).scalar_one()
        )
    return {
        "enabled": enabled,
        "required": enabled and users > 0,
        "bootstrap_required": users == 0,
        "users": users,
        "active_users": active_users,
        "admins": admins,
    }


def auth_status() -> dict[str, Any]:
    global _AUTH_STATUS_CACHE
    enabled = auth_enabled()
    now = time.monotonic()
    with _AUTH_STATUS_CACHE_LOCK:
        cached = _AUTH_STATUS_CACHE
        if cached is not None:
            expires_at, cached_enabled, data = cached
            if cached_enabled == enabled and expires_at > now:
                return dict(data)

    data = _load_auth_status(enabled)
    with _AUTH_STATUS_CACHE_LOCK:
        _AUTH_STATUS_CACHE = (time.monotonic() + AUTH_STATUS_CACHE_TTL_SECONDS, enabled, dict(data))
    return dict(data)


def bootstrap_admin(
    *,
    username: str,
    password: str,
    email: str | None = None,
    display_name: str | None = None,
) -> dict[str, Any]:
    _validate_password(password)
    username = _normalize_username(username)
    email = _normalize_email(email)
    with session_scope() as session:
        _lock_admin_cardinality(session)
        existing = int(session.execute(_sql("SELECT COUNT(*) FROM app_users")).scalar_one())
        if existing > 0:
            raise ValueError("bootstrap admin is allowed only when app_users is empty")
        row = session.execute(
            _sql(
                """
                INSERT INTO app_users
                    (username, display_name, email, role, status, password_hash, password_changed_at)
                VALUES
                    (:username, :display_name, :email, 'ADMIN', 'ACTIVE', :password_hash, now())
                RETURNING id, username, display_name, email, role, status, created_at, last_login_at
                """
            ),
            {
                "username": username,
                "display_name": display_name or username,
                "email": email,
                "password_hash": _password_hash(password),
            },
        ).mappings().one()
        user = _public_user(row)
    invalidate_auth_status_cache()
    audit_log(action="auth.bootstrap_admin", actor_user_id=user["id"], target_user_id=user["id"])
    return user


def create_invite(
    *,
    actor_user_id: int,
    label: str | None = None,
    max_uses: int = 1,
    expires_in_days: int | None = 7,
) -> dict[str, Any]:
    if max_uses < 1 or max_uses > 100:
        raise ValueError("max_uses must be between 1 and 100")
    code = INVITE_PREFIX + secrets.token_urlsafe(24)
    expires_at = utcnow() + timedelta(days=expires_in_days) if expires_in_days else None
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                INSERT INTO registration_invites
                    (code_hash, label, role, max_uses, expires_at, created_by_user_id)
                VALUES
                    (:code_hash, :label, 'USER', :max_uses, :expires_at, :actor_user_id)
                RETURNING id, label, role, max_uses, used_count, expires_at, revoked_at, created_at
                """
            ),
            {
                "code_hash": _hash_secret(code),
                "label": label,
                "max_uses": max_uses,
                "expires_at": expires_at,
                "actor_user_id": actor_user_id,
            },
        ).mappings().one()
    audit_log(action="auth.invite.create", actor_user_id=actor_user_id, details={"invite_id": int(row["id"])})
    data = dict(row)
    data["code"] = code
    return data


def list_invites() -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.execute(
            _sql(
                """
                SELECT id, label, role, max_uses, used_count, expires_at, revoked_at, created_by_user_id, created_at
                FROM registration_invites
                ORDER BY id DESC
                LIMIT 200
                """
            )
        ).mappings().all()
    return [dict(row) for row in rows]


def revoke_invite(*, invite_id: int, actor_user_id: int) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                UPDATE registration_invites
                SET revoked_at = COALESCE(revoked_at, now()), updated_at = now()
                WHERE id = :invite_id
                RETURNING id, label, role, max_uses, used_count, expires_at, revoked_at, created_at
                """
            ),
            {"invite_id": invite_id},
        ).mappings().one_or_none()
    if row:
        audit_log(action="auth.invite.revoke", actor_user_id=actor_user_id, details={"invite_id": invite_id})
        return dict(row)
    return None


def register_user(
    *,
    invite_code: str,
    username: str,
    password: str,
    email: str | None = None,
    display_name: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    _validate_password(password)
    username = _normalize_username(username)
    email = _normalize_email(email)
    now = utcnow()
    with session_scope() as session:
        invite = session.execute(
            _sql(
                """
                SELECT *
                FROM registration_invites
                WHERE code_hash = :code_hash
                FOR UPDATE
                """
            ),
            {"code_hash": _hash_secret(invite_code)},
        ).mappings().one_or_none()
        if not invite:
            raise ValueError("invite not found")
        if invite["role"] != "USER":
            raise ValueError("invite role is invalid")
        if invite["revoked_at"] is not None:
            raise ValueError("invite has been revoked")
        if invite["expires_at"] is not None and invite["expires_at"] < now:
            raise ValueError("invite has expired")
        if int(invite["used_count"]) >= int(invite["max_uses"]):
            raise ValueError("invite has no remaining uses")

        row = session.execute(
            _sql(
                """
                INSERT INTO app_users
                    (username, display_name, email, role, status, password_hash, password_changed_at)
                VALUES
                    (:username, :display_name, :email, 'USER', 'ACTIVE', :password_hash, now())
                RETURNING id, username, display_name, email, role, status, created_at, last_login_at
                """
            ),
            {
                "username": username,
                "display_name": display_name or username,
                "email": email,
                "password_hash": _password_hash(password),
            },
        ).mappings().one()
        session.execute(
            _sql(
                """
                UPDATE registration_invites
                SET used_count = used_count + 1, updated_at = now()
                WHERE id = :invite_id
                """
            ),
            {"invite_id": invite["id"]},
        )
        user = _public_user(row)
    invalidate_auth_status_cache()
    audit_log(
        action="auth.register",
        target_user_id=user["id"],
        ip_address=ip_address,
        user_agent=user_agent,
        details={"invite_id": int(invite["id"])},
    )
    return user


def login(
    *,
    username_or_email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    identity = username_or_email.strip()
    error: Exception | None = None
    session_token: str | None = None
    session_row: dict[str, Any] | None = None
    user: dict[str, Any] | None = None
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                SELECT *
                FROM app_users
                WHERE lower(username) = lower(:identity)
                   OR (email IS NOT NULL AND lower(email) = lower(:identity))
                FOR UPDATE
                """
            ),
            {"identity": identity},
        ).mappings().one_or_none()
        # Take the decision timestamp only after the row lock is held.  A login
        # that waited behind the threshold-crossing failure must observe that
        # transaction's freshly persisted lock before checking the password.
        now = utcnow()
        if not row:
            error = ValueError("invalid username or password")
        elif row["status"] != "ACTIVE":
            error = PermissionError("user is disabled")
        elif row["locked_until"] is not None and row["locked_until"] > now:
            error = PermissionError("user is temporarily locked")
        elif not _verify_password(password, row["password_hash"]):
            failed_count = int(row.get("failed_login_count") or 0) + 1
            locked_until = now + timedelta(minutes=LOGIN_LOCK_MINUTES) if failed_count >= LOGIN_MAX_FAILED_ATTEMPTS else None
            session.execute(
                _sql(
                    """
                    UPDATE app_users
                    SET failed_login_count = :failed_count,
                        locked_until = :locked_until,
                        updated_at = now()
                    WHERE id = :id
                    """
                ),
                {
                    "id": row["id"],
                    "failed_count": failed_count,
                    "locked_until": locked_until,
                },
            )
            error = ValueError("invalid username or password")
        else:
            session_token = secrets.token_urlsafe(40)
            session_row = dict(
                session.execute(
                    _sql(
                        """
                        INSERT INTO auth_sessions
                            (session_hash, user_id, idle_expires_at, absolute_expires_at, ip_address, user_agent)
                        VALUES
                            (:session_hash, :user_id, :idle_expires_at, :absolute_expires_at, :ip_address, :user_agent)
                        RETURNING id, created_at, idle_expires_at, absolute_expires_at
                        """
                    ),
                    {
                        "session_hash": _hash_secret(session_token),
                        "user_id": row["id"],
                        "idle_expires_at": now + timedelta(hours=SESSION_IDLE_HOURS),
                        "absolute_expires_at": now + timedelta(days=SESSION_ABSOLUTE_DAYS),
                        "ip_address": ip_address,
                        "user_agent": user_agent,
                    },
                ).mappings().one()
            )
            user_row = session.execute(
                _sql(
                    """
                    UPDATE app_users
                    SET last_login_at = now(),
                        failed_login_count = 0,
                        locked_until = NULL,
                        updated_at = now()
                    WHERE id = :id
                    RETURNING id, username, display_name, email, role, status, created_at, last_login_at
                    """
                ),
                {"id": row["id"]},
            ).mappings().one()
            user = _public_user(user_row)
    if error is not None:
        raise error
    if session_token is None or session_row is None or user is None:
        raise RuntimeError("login failed without an explicit error")
    audit_log(
        action="auth.login",
        actor_user_id=user["id"],
        target_user_id=user["id"],
        ip_address=ip_address,
        user_agent=user_agent,
        details={"session_id": int(session_row["id"])},
    )
    return {
        "session_token": session_token,
        "session": dict(session_row),
        "user": user,
        "cookie_max_age": SESSION_ABSOLUTE_DAYS * 24 * 3600,
    }


def _should_touch_session(last_seen: datetime | None, now: datetime) -> bool:
    # PERF-AUDIT ⑤a 节流:last_seen 未知 或 距今 ≥ SESSION_TOUCH_THROTTLE_SECONDS → 写;否则跳(最近刚 touch 过)。
    if last_seen is None:
        return True
    return (now - last_seen).total_seconds() >= SESSION_TOUCH_THROTTLE_SECONDS


def get_user_by_session_token(session_token: str | None, *, touch: bool = True) -> CurrentUser | None:
    if not session_token:
        return None
    now = utcnow()
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                SELECT u.id, u.username, u.display_name, u.email, u.role, u.status,
                       s.id AS session_id, s.idle_expires_at, s.absolute_expires_at, s.revoked_at,
                       s.last_seen_at
                FROM auth_sessions s
                JOIN app_users u ON u.id = s.user_id
                WHERE s.session_hash = :session_hash
                """
            ),
            {"session_hash": _hash_secret(session_token)},
        ).mappings().one_or_none()
        if not row:
            return None
        if row["status"] != "ACTIVE" or row["revoked_at"] is not None:
            return None
        if row["idle_expires_at"] <= now or row["absolute_expires_at"] <= now:
            return None
        if touch and _should_touch_session(row.get("last_seen_at"), now):
            # PERF-AUDIT ⑤a：last_seen_at 在 SESSION_TOUCH_THROTTLE_SECONDS 内则跳过(省每请求写放大);
            # M(60s) ≪ idle(12h) → 活跃会话 idle_expires_at 仍远在前、不误过期。
            next_idle = min(now + timedelta(hours=SESSION_IDLE_HOURS), row["absolute_expires_at"])
            session.execute(
                _sql(
                    """
                    UPDATE auth_sessions
                    SET last_seen_at = now(), idle_expires_at = :idle_expires_at
                    WHERE id = :session_id
                    """
                ),
                {"session_id": row["session_id"], "idle_expires_at": next_idle},
            )
        return _row_to_user(row)


def get_user_by_api_token(token: str | None) -> CurrentUser | None:
    if not token:
        return None
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                SELECT u.id, u.username, u.display_name, u.email, u.role, u.status,
                       t.id AS token_id, t.scopes, t.expires_at, t.revoked_at
                FROM auth_api_tokens t
                JOIN app_users u ON u.id = t.user_id
                WHERE t.token_hash = :token_hash
                """
            ),
            {"token_hash": _hash_secret(token)},
        ).mappings().one_or_none()
        if not row:
            return None
        if row["status"] != "ACTIVE" or row["revoked_at"] is not None:
            return None
        if row["expires_at"] is not None and row["expires_at"] <= utcnow():
            return None
        session.execute(_sql("UPDATE auth_api_tokens SET last_used_at = now() WHERE id = :id"), {"id": row["token_id"]})
        return _row_to_user(row)


def logout(*, session_token: str | None, actor_user_id: int | None = None) -> bool:
    if not session_token:
        return False
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                UPDATE auth_sessions
                SET revoked_at = COALESCE(revoked_at, now()), revoked_reason = 'logout'
                WHERE session_hash = :session_hash
                RETURNING id, user_id
                """
            ),
            {"session_hash": _hash_secret(session_token)},
        ).mappings().one_or_none()
    if row:
        audit_log(action="auth.logout", actor_user_id=actor_user_id or int(row["user_id"]), target_user_id=int(row["user_id"]))
        return True
    return False


def logout_all_sessions(*, user_id: int, actor_user_id: int | None = None) -> dict[str, Any]:
    with session_scope() as session:
        rows = session.execute(
            _sql(
                """
                UPDATE auth_sessions
                SET revoked_at = COALESCE(revoked_at, now()), revoked_reason = 'logout_all'
                WHERE user_id = :user_id AND revoked_at IS NULL
                RETURNING id
                """
            ),
            {"user_id": user_id},
        ).mappings().all()
    audit_log(
        action="auth.logout_all",
        actor_user_id=actor_user_id or user_id,
        target_user_id=user_id,
        details={"session_count": len(rows)},
    )
    return {"user_id": user_id, "revoked_count": len(rows)}


def me(user: CurrentUser) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "email": user.email,
        "role": user.role,
        "status": user.status,
    }


def list_sessions(user_id: int) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.execute(
            _sql(
                """
                SELECT id, created_at, last_seen_at, idle_expires_at, absolute_expires_at,
                       revoked_at, revoked_reason, ip_address, user_agent, device_label
                FROM auth_sessions
                WHERE user_id = :user_id
                ORDER BY id DESC
                LIMIT 100
                """
            ),
            {"user_id": user_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def revoke_session(*, actor_user_id: int, session_id: int, target_user_id: int | None = None) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                UPDATE auth_sessions
                SET revoked_at = COALESCE(revoked_at, now()), revoked_reason = 'manual_revoke'
                WHERE id = :session_id
                  AND (:target_user_id IS NULL OR user_id = :target_user_id)
                RETURNING id, user_id, revoked_at
                """
            ),
            {"session_id": session_id, "target_user_id": target_user_id},
        ).mappings().one_or_none()
    if row:
        audit_log(
            action="auth.session.revoke",
            actor_user_id=actor_user_id,
            target_user_id=int(row["user_id"]),
            details={"session_id": session_id},
        )
        return dict(row)
    return None


def create_api_token(
    *,
    user_id: int,
    name: str,
    scopes: list[str] | None = None,
    expires_in_days: int | None = None,
) -> dict[str, Any]:
    token = API_TOKEN_PREFIX + secrets.token_urlsafe(32)
    expires_at = utcnow() + timedelta(days=expires_in_days) if expires_in_days else None
    scopes = _normalize_api_token_scopes(scopes)
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                INSERT INTO auth_api_tokens (token_hash, user_id, name, scopes, expires_at)
                VALUES (:token_hash, :user_id, :name, :scopes, :expires_at)
                RETURNING id, user_id, name, scopes, expires_at, last_used_at, revoked_at, created_at
                """
            ),
            {
                "token_hash": _hash_secret(token),
                "user_id": user_id,
                "name": name.strip() or "API Token",
                "scopes": scopes,
                "expires_at": expires_at,
            },
        ).mappings().one()
    audit_log(action="auth.api_token.create", actor_user_id=user_id, target_user_id=user_id, details={"token_id": int(row["id"])})
    data = dict(row)
    data["token"] = token
    return data


def list_api_tokens(user_id: int) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.execute(
            _sql(
                """
                SELECT id, user_id, name, scopes, expires_at, last_used_at, revoked_at, created_at
                FROM auth_api_tokens
                WHERE user_id = :user_id
                ORDER BY id DESC
                LIMIT 100
                """
            ),
            {"user_id": user_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def revoke_api_token(*, user_id: int, token_id: int) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                UPDATE auth_api_tokens
                SET revoked_at = COALESCE(revoked_at, now())
                WHERE id = :token_id AND user_id = :user_id
                RETURNING id, user_id, name, scopes, expires_at, last_used_at, revoked_at, created_at
                """
            ),
            {"token_id": token_id, "user_id": user_id},
        ).mappings().one_or_none()
    if row:
        audit_log(action="auth.api_token.revoke", actor_user_id=user_id, target_user_id=user_id, details={"token_id": token_id})
        return dict(row)
    return None


def list_users() -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.execute(
            _sql(
                """
                SELECT id, username, display_name, email, role, status, created_at, last_login_at
                FROM app_users
                ORDER BY id ASC
                LIMIT 500
                """
            )
        ).mappings().all()
    return [_public_user(row) for row in rows]


def get_public_user(user_id: int) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                SELECT id, username, display_name, email, role, status, created_at, last_login_at
                FROM app_users
                WHERE id = :user_id
                """
            ),
            {"user_id": int(user_id)},
        ).mappings().one_or_none()
    return _public_user(row) if row else None


def set_user_status(*, actor_user_id: int, user_id: int, status: str) -> dict[str, Any] | None:
    if status not in USER_STATUSES:
        raise ValueError("invalid user status")
    if status != "ACTIVE" and int(actor_user_id) == int(user_id):
        raise ValueError("administrators cannot disable themselves")
    with session_scope() as session:
        if status != "ACTIVE":
            _lock_admin_cardinality(session)
            target = session.execute(
                _sql(
                    """
                    SELECT id, role, status
                    FROM app_users
                    WHERE id = :user_id
                    FOR UPDATE
                    """
                ),
                {"user_id": user_id},
            ).mappings().one_or_none()
            if target is None:
                return None
            if target["role"] == "ADMIN" and target["status"] == "ACTIVE":
                active_admins = int(
                    session.execute(
                        _sql(
                            """
                            SELECT COUNT(*)
                            FROM app_users
                            WHERE role = 'ADMIN' AND status = 'ACTIVE'
                            """
                        )
                    ).scalar_one()
                )
                if active_admins <= 1:
                    raise ValueError("cannot disable the last active administrator")
        row = session.execute(
            _sql(
                """
                UPDATE app_users
                SET status = :status, updated_at = now()
                WHERE id = :user_id
                RETURNING id, username, display_name, email, role, status, created_at, last_login_at
                """
            ),
            {"user_id": user_id, "status": status},
        ).mappings().one_or_none()
        if row and status != "ACTIVE":
            session.execute(
                _sql(
                    """
                    UPDATE auth_sessions
                    SET revoked_at = COALESCE(revoked_at, now()), revoked_reason = 'user_disabled'
                    WHERE user_id = :user_id AND revoked_at IS NULL
                    """
                ),
                {"user_id": user_id},
            )
    if row:
        invalidate_auth_status_cache()
        audit_log(action="auth.user.status", actor_user_id=actor_user_id, target_user_id=user_id, details={"status": status})
        return _public_user(row)
    return None


def create_password_reset_code(*, actor_user_id: int, user_id: int, expires_in_minutes: int = 30) -> dict[str, Any]:
    if expires_in_minutes < 5 or expires_in_minutes > 24 * 60:
        raise ValueError("expires_in_minutes must be between 5 and 1440")
    code = RESET_PREFIX + secrets.token_urlsafe(24)
    with session_scope() as session:
        # DM-4 P0: 发新码即作废该用户旧的未用/未撤销码,让 revoked_at 真正承载语义
        # (reset_password 已据 revoked_at 拒绝失效码);同时杜绝多码并存的越权重置风险。
        session.execute(
            _sql(
                """
                UPDATE password_reset_codes
                SET revoked_at = now()
                WHERE user_id = :user_id AND used_at IS NULL AND revoked_at IS NULL
                """
            ),
            {"user_id": user_id},
        )
        row = session.execute(
            _sql(
                """
                INSERT INTO password_reset_codes (code_hash, user_id, created_by_user_id, expires_at)
                VALUES (:code_hash, :user_id, :actor_user_id, :expires_at)
                RETURNING id, user_id, expires_at, used_at, revoked_at, created_at
                """
            ),
            {
                "code_hash": _hash_secret(code),
                "user_id": user_id,
                "actor_user_id": actor_user_id,
                "expires_at": utcnow() + timedelta(minutes=expires_in_minutes),
            },
        ).mappings().one()
    audit_log(action="auth.password_reset.create", actor_user_id=actor_user_id, target_user_id=user_id, details={"reset_id": int(row["id"])})
    data = dict(row)
    data["code"] = code
    return data


def reset_password(*, reset_code: str, new_password: str, ip_address: str | None = None, user_agent: str | None = None) -> dict[str, Any]:
    _validate_password(new_password)
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                SELECT *
                FROM password_reset_codes
                WHERE code_hash = :code_hash
                FOR UPDATE
                """
            ),
            {"code_hash": _hash_secret(reset_code)},
        ).mappings().one_or_none()
        if not row:
            raise ValueError("reset code not found")
        if row["used_at"] is not None or row["revoked_at"] is not None:
            raise ValueError("reset code is no longer valid")
        if row["expires_at"] <= utcnow():
            raise ValueError("reset code has expired")
        session.execute(
            _sql(
                """
                UPDATE app_users
                SET password_hash = :password_hash,
                    password_changed_at = now(),
                    failed_login_count = 0,
                    locked_until = NULL,
                    updated_at = now()
                WHERE id = :user_id
                """
            ),
            {"user_id": row["user_id"], "password_hash": _password_hash(new_password)},
        )
        session.execute(_sql("UPDATE password_reset_codes SET used_at = now() WHERE id = :id"), {"id": row["id"]})
        session.execute(
            _sql(
                """
                UPDATE auth_sessions
                SET revoked_at = COALESCE(revoked_at, now()), revoked_reason = 'password_reset'
                WHERE user_id = :user_id AND revoked_at IS NULL
                """
            ),
            {"user_id": row["user_id"]},
        )
    audit_log(
        action="auth.password_reset.consume",
        target_user_id=int(row["user_id"]),
        ip_address=ip_address,
        user_agent=user_agent,
        details={"reset_id": int(row["id"])},
    )
    return {"user_id": int(row["user_id"])}


def list_audit_logs(limit: int = 200) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.execute(
            _sql(
                """
                SELECT id, actor_user_id, target_user_id, action, result, ip_address, user_agent, details, created_at
                FROM auth_audit_logs
                ORDER BY id DESC
                LIMIT :limit
                """
            ),
            {"limit": limit},
        ).mappings().all()
    return [dict(row) for row in rows]
