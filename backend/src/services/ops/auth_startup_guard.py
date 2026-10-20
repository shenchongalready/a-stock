from __future__ import annotations

import logging

from src.config.runtime_env import env_flag
from src.infrastructure.postgres import fetch_val
from src.services.ops.auth_service import auth_enabled


ALLOW_INSECURE_MULTIUSER_ENV = "ALLOW_INSECURE_MULTIUSER"


def allow_insecure_multiuser() -> bool:
    # ST-5 settings 收口:经 runtime_env 统一读点(真值集与原 _TRUTHY 同·默认 false 保真)
    return env_flag(ALLOW_INSECURE_MULTIUSER_ENV, "false")


def active_app_user_count() -> int:
    value = fetch_val("SELECT COUNT(*) FROM app_users WHERE status = 'ACTIVE'")
    return int(value or 0)


def enforce_multiuser_auth_fail_closed(*, logger: logging.Logger | None = None) -> dict[str, int | bool]:
    """Fail closed when multi-user data exists but global authentication is disabled."""
    enabled = auth_enabled()
    if enabled:
        return {"auth_enabled": True, "active_users": -1, "override": False}

    active_users = active_app_user_count()
    override = allow_insecure_multiuser()
    if active_users > 1 and not override:
        raise RuntimeError(
            "multi-tenant deployment with AUTH_ENABLED=false would expose cross-tenant data; "
            "enable authentication or set ALLOW_INSECURE_MULTIUSER=true only for explicit local/dev override"
        )
    if active_users > 1 and override:
        (logger or logging.getLogger(__name__)).warning(
            "INSECURE MULTIUSER AUTH OVERRIDE: AUTH_ENABLED=false with active_users=%s; "
            "cross-tenant data exposure is possible",
            active_users,
        )
    return {"auth_enabled": False, "active_users": active_users, "override": override}
