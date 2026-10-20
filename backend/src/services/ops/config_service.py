from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text as _sql

from src.config.settings import settings
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_one_returning, session_scope
from src.infrastructure.tenant_context import DB_ROLE_BYPASS, db_role_context


OFFICIAL_LLM_PROVIDERS: dict[str, dict[str, Any]] = {
    "OPENAI": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-5.4-mini", "gpt-5.4", "gpt-4.1-mini"],
        "default_model": "gpt-5.4-mini",
    },
    "DEEPSEEK": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "default_model": "deepseek-chat",
    },
    "QWEN": {
        "label": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "default_model": "qwen-plus",
    },
    "MOONSHOT": {
        "label": "Moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k"],
        "default_model": "moonshot-v1-8k",
    },
    "SILICONFLOW": {
        "label": "SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": ["Qwen/Qwen2.5-72B-Instruct", "deepseek-ai/DeepSeek-V3"],
        "default_model": "Qwen/Qwen2.5-72B-Instruct",
    },
}

TUSHARE_PROVIDER_KEY = "tushare"
SECRET_VERSION = 1


def utcnow() -> datetime:
    return datetime.now(UTC)


def _fernet() -> Fernet:
    raw = settings.config_secret_key or "a-stock-dev-config-secret"
    try:
        key = raw.encode("ascii")
        if len(base64.urlsafe_b64decode(key + b"===")) == 32:
            return Fernet(key)
    except Exception:  # noqa: BLE001
        pass
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(secret: str | None) -> str | None:
    value = (secret or "").strip()
    if not value:
        return None
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("stored secret cannot be decrypted; check CONFIG_SECRET_KEY") from exc


def mask_secret(secret: str | None) -> str | None:
    if not secret:
        return None
    if len(secret) <= 8:
        return "*" * len(secret)
    return f"{secret[:4]}...{secret[-4:]}"


def redact_error(message: str | None) -> str | None:
    if not message:
        return None
    redacted = str(message)
    for key in ("authorization", "api_key", "apikey", "token", "secret", "password"):
        redacted = redacted.replace(key, "[redacted-key]")
        redacted = redacted.replace(key.upper(), "[redacted-key]")
    return redacted[:800]


def _json(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False)


def _row_dict(row: Any) -> dict[str, Any]:
    return dict(row) if row is not None else {}


def official_llm_providers() -> dict[str, dict[str, Any]]:
    return OFFICIAL_LLM_PROVIDERS


def _validate_custom_base_url(base_url: str) -> str:
    value = (base_url or "").strip().rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("自定义中转站必须使用 HTTPS Base URL")
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        raise ValueError("自定义中转站不允许指向 localhost 或本地域名")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return value
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        raise ValueError("自定义中转站不允许指向内网、回环或保留地址")
    return value


def get_system_tushare_runtime_config() -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT *
        FROM system_provider_settings
        WHERE provider_key = :provider_key
        """,
        {"provider_key": TUSHARE_PROVIDER_KEY},
    )
    if row:
        data = _row_dict(row)
        cfg = data.get("settings") or {}
        token = decrypt_secret(data.get("encrypted_secret"))
        rate_per_minute = int(_coalesce(cfg.get("rate_per_minute"), settings.tushare_rate_per_minute))
        min_interval_seconds = float(_coalesce(cfg.get("min_interval_seconds"), settings.tushare_min_interval_seconds))
        return {
            "source": "postgres",
            "token": token or "",
            "api_url": data.get("base_url") or cfg.get("api_url") or settings.tushare_api_url,
            "rate_per_minute": rate_per_minute,
            "min_interval_seconds": min_interval_seconds,
            "parallel_workers": _normalize_tushare_parallel_workers(
                cfg.get("parallel_workers"),
                rate_per_minute,
            ),
            "verify_token_url": cfg.get("verify_token_url") or settings.tushare_verify_token_url,
            "mcp_url": cfg.get("mcp_url") or settings.tushare_mcp_url,
            "enabled": bool(data.get("enabled")),
            "tested_at": data.get("tested_at"),
            "test_status": data.get("test_status"),
            "test_error": data.get("test_error"),
        }
    return {
        "source": "env",
        "token": settings.tushare_token,
        "api_url": settings.tushare_api_url,
        "rate_per_minute": settings.tushare_rate_per_minute,
        "min_interval_seconds": settings.tushare_min_interval_seconds,
        "parallel_workers": _normalize_tushare_parallel_workers(settings.tushare_parallel_workers, settings.tushare_rate_per_minute),
        "verify_token_url": settings.tushare_verify_token_url,
        "mcp_url": settings.tushare_mcp_url,
        "enabled": bool(settings.tushare_token),
        "tested_at": None,
        "test_status": "ENV" if settings.tushare_token else None,
        "test_error": None,
    }


def make_system_tushare_client(timeout: int = 60):
    """Build a :class:`TushareClient` from the system (DB-or-env) Tushare config.

    Service-layer factory (CONSOLIDATE-001 P1): the dynamic admin config stored
    in PostgreSQL is resolved here and **injected** into the infra client, so
    ``infrastructure/tushare_client.py`` no longer imports the service layer.
    Replicates the resolution the old ``TushareClient.__init__`` did internally
    (token / api_url fall back to ``settings`` via ``or``; rate / interval via
    ``_coalesce``) — behaviour is unchanged for the same config values.
    """
    from src.infrastructure.tushare_client import TushareClient  # local import: avoid infra↔service cycle

    runtime = get_system_tushare_runtime_config()
    return TushareClient(
        token=runtime.get("token") or settings.tushare_token,
        api_url=runtime.get("api_url") or settings.tushare_api_url,
        rate_per_minute=_coalesce(runtime.get("rate_per_minute"), settings.tushare_rate_per_minute),
        min_interval_seconds=_coalesce(runtime.get("min_interval_seconds"), settings.tushare_min_interval_seconds),
        timeout=timeout,
    )


def is_system_tushare_configured() -> bool:
    cfg = get_system_tushare_runtime_config()
    return bool(cfg.get("enabled") and cfg.get("token") and cfg.get("api_url"))


def _normalize_tushare_parallel_workers(value: Any, rate_per_minute: int | None = None) -> int:
    rate = max(1, int(rate_per_minute or settings.tushare_rate_per_minute or 180))
    derived = max(1, min(16, rate // 15 or 1))
    try:
        workers = int(value)
    except Exception:  # noqa: BLE001
        workers = int(getattr(settings, "tushare_parallel_workers", derived) or derived)
    if workers <= 0:
        workers = derived
    return max(1, min(workers, 16))


def _coalesce(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None


def get_system_tushare_parallel_workers(default: int | None = None) -> int:
    return derive_system_tushare_parallel_workers(get_system_tushare_runtime_config(), default)


def derive_system_tushare_parallel_workers(cfg: dict[str, Any], default: int | None = None) -> int:
    """B-P0-4:cfg 传入版(已持有 runtime config 的调用方免重查 system_provider_settings;
    dashboard 原 configured/workers 各自重查=同表 3 连查)。逻辑与 get_* 版逐字同。"""
    return _normalize_tushare_parallel_workers(
        _coalesce(cfg.get("parallel_workers"), default),
        int(_coalesce(cfg.get("rate_per_minute"), settings.tushare_rate_per_minute)),
    )


def get_system_tushare_config() -> dict[str, Any]:
    cfg = get_system_tushare_runtime_config()
    return {
        "provider_key": TUSHARE_PROVIDER_KEY,
        "provider_type": "MARKET_DATA",
        "display_name": "Tushare Pro",
        "source": cfg["source"],
        "base_url": cfg["api_url"],
        "api_url": cfg["api_url"],
        "rate_per_minute": cfg["rate_per_minute"],
        "min_interval_seconds": cfg["min_interval_seconds"],
        "parallel_workers": cfg["parallel_workers"],
        "verify_token_url": cfg["verify_token_url"],
        "mcp_url": cfg["mcp_url"],
        "enabled": cfg["enabled"],
        "has_token": bool(cfg.get("token")),
        "token_mask": mask_secret(cfg.get("token")),
        "tested_at": cfg.get("tested_at"),
        "test_status": cfg.get("test_status"),
        "test_error": cfg.get("test_error"),
    }


def upsert_system_tushare_config(
    *,
    actor_user_id: int,
    token: str | None = None,
    api_url: str | None = None,
    rate_per_minute: int | None = None,
    min_interval_seconds: float | None = None,
    parallel_workers: int | None = None,
    verify_token_url: str | None = None,
    mcp_url: str | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    current = get_system_tushare_runtime_config()
    final_api_url = (api_url or current.get("api_url") or settings.tushare_api_url).strip().rstrip("/")
    if not final_api_url.startswith("https://"):
        raise ValueError("Tushare API 地址必须使用 HTTPS")
    final_settings = {
        "api_url": final_api_url,
        "rate_per_minute": int(_coalesce(rate_per_minute, current.get("rate_per_minute"), settings.tushare_rate_per_minute)),
        "min_interval_seconds": float(
            _coalesce(min_interval_seconds, current.get("min_interval_seconds"), settings.tushare_min_interval_seconds)
        ),
        "parallel_workers": _normalize_tushare_parallel_workers(
            parallel_workers if parallel_workers is not None else current.get("parallel_workers"),
            int(_coalesce(rate_per_minute, current.get("rate_per_minute"), settings.tushare_rate_per_minute)),
        ),
        "verify_token_url": (verify_token_url or current.get("verify_token_url") or settings.tushare_verify_token_url),
        "mcp_url": (mcp_url if mcp_url is not None else current.get("mcp_url") or settings.tushare_mcp_url),
    }
    encrypted = encrypt_secret(token) if token and token.strip() else None
    with session_scope() as session:
        existing = session.execute(
            _sql("SELECT encrypted_secret FROM system_provider_settings WHERE provider_key = :provider_key"),
            {"provider_key": TUSHARE_PROVIDER_KEY},
        ).mappings().one_or_none()
        encrypted_secret = encrypted if encrypted is not None else (existing or {}).get("encrypted_secret")
        session.execute(
            _sql(
                """
                INSERT INTO system_provider_settings (
                    provider_key, provider_type, display_name, base_url, encrypted_secret,
                    secret_version, settings, enabled, created_by_user_id, updated_by_user_id
                ) VALUES (
                    :provider_key, 'MARKET_DATA', 'Tushare Pro', :base_url, :encrypted_secret,
                    :secret_version, CAST(:settings AS jsonb), :enabled, :actor_user_id, :actor_user_id
                )
                ON CONFLICT (provider_key) DO UPDATE SET
                    base_url = EXCLUDED.base_url,
                    encrypted_secret = EXCLUDED.encrypted_secret,
                    secret_version = EXCLUDED.secret_version,
                    settings = EXCLUDED.settings,
                    enabled = EXCLUDED.enabled,
                    updated_by_user_id = EXCLUDED.updated_by_user_id,
                    updated_at = now()
                """
            ),
            {
                "provider_key": TUSHARE_PROVIDER_KEY,
                "base_url": final_api_url,
                "encrypted_secret": encrypted_secret,
                "secret_version": SECRET_VERSION,
                "settings": _json(final_settings),
                "enabled": enabled,
                "actor_user_id": actor_user_id,
            },
        )
    return get_system_tushare_config()


def mark_system_tushare_test(status: str, error_message: str | None = None) -> dict[str, Any]:
    execute(
        """
        UPDATE system_provider_settings
        SET tested_at = now(), test_status = :status, test_error = :error_message, updated_at = now()
        WHERE provider_key = :provider_key
        """,
        {
            "provider_key": TUSHARE_PROVIDER_KEY,
            "status": status,
            "error_message": redact_error(error_message),
        },
    )
    return get_system_tushare_config()


def _profile_public(row: Any) -> dict[str, Any]:
    data = _row_dict(row)
    encrypted = data.pop("encrypted_api_key", None)
    api_key = decrypt_secret(encrypted) if encrypted else None
    data["has_api_key"] = bool(api_key)
    data["api_key_mask"] = mask_secret(api_key)
    return data


def list_llm_profiles(user_id: int) -> list[dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT *
        FROM llm_profiles
        WHERE user_id = :user_id
        ORDER BY is_default DESC, id DESC
        """,
        {"user_id": user_id},
    )
    return [_profile_public(row) for row in rows]


def get_llm_profile_public(*, user_id: int, profile_id: int) -> dict[str, Any] | None:
    row = fetch_one(
        """
        SELECT *
        FROM llm_profiles
        WHERE id = :profile_id AND user_id = :user_id
        """,
        {"profile_id": int(profile_id), "user_id": int(user_id)},
    )
    return _profile_public(row) if row else None


def _resolve_llm_provider(provider: str, provider_kind: str, base_url: str | None) -> tuple[str, str, str]:
    normalized_provider = provider.strip().upper()
    normalized_kind = provider_kind.strip().upper()
    if normalized_kind == "OFFICIAL":
        if normalized_provider not in OFFICIAL_LLM_PROVIDERS:
            raise ValueError("不支持的官方 LLM Provider")
        return normalized_provider, "OFFICIAL", OFFICIAL_LLM_PROVIDERS[normalized_provider]["base_url"]
    return normalized_provider or "CUSTOM", "CUSTOM", _validate_custom_base_url(base_url or "")


def _ensure_single_default(session: Any, user_id: int, profile_id: int | None = None) -> None:
    params: dict[str, Any] = {"user_id": user_id}
    where = "user_id = :user_id"
    if profile_id is not None:
        where += " AND id <> :profile_id"
        params["profile_id"] = int(profile_id)
    session.execute(
        _sql(
            f"""
            UPDATE llm_profiles
            SET is_default = false, updated_at = now()
            WHERE {where}
            """
        ),
        params,
    )


def create_llm_profile(
    *,
    user_id: int,
    name: str,
    provider: str,
    provider_kind: str,
    api_key: str,
    model: str | None = None,
    base_url: str | None = None,
    enabled: bool = True,
    is_default: bool = False,
    timeout_seconds: int = 60,
    max_retries: int = 2,
) -> dict[str, Any]:
    resolved_provider, resolved_kind, resolved_base_url = _resolve_llm_provider(provider, provider_kind, base_url)
    resolved_model = (model or OFFICIAL_LLM_PROVIDERS.get(resolved_provider, {}).get("default_model") or "").strip()
    if not resolved_model:
        raise ValueError("LLM model 不能为空")
    encrypted = encrypt_secret(api_key)
    if not encrypted:
        raise ValueError("LLM API Key 不能为空")
    with session_scope() as session:
        count = int(session.execute(_sql("SELECT COUNT(*) FROM llm_profiles WHERE user_id = :user_id"), {"user_id": user_id}).scalar_one())
        default_flag = bool(is_default or count == 0)
        if default_flag:
            _ensure_single_default(session, user_id)
        row = session.execute(
            _sql(
                """
                INSERT INTO llm_profiles (
                    user_id, name, provider, provider_kind, base_url, model, encrypted_api_key,
                    secret_version, enabled, is_default, timeout_seconds, max_retries
                ) VALUES (
                    :user_id, :name, :provider, :provider_kind, :base_url, :model, :encrypted_api_key,
                    :secret_version, :enabled, :is_default, :timeout_seconds, :max_retries
                )
                RETURNING *
                """
            ),
            {
                "user_id": user_id,
                "name": name.strip() or resolved_provider,
                "provider": resolved_provider,
                "provider_kind": resolved_kind,
                "base_url": resolved_base_url,
                "model": resolved_model,
                "encrypted_api_key": encrypted,
                "secret_version": SECRET_VERSION,
                "enabled": enabled,
                "is_default": default_flag,
                "timeout_seconds": int(timeout_seconds),
                "max_retries": int(max_retries),
            },
        ).mappings().one()
    return _profile_public(row)


def update_llm_profile(
    *,
    user_id: int,
    profile_id: int,
    name: str,
    provider: str,
    provider_kind: str,
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    enabled: bool = True,
    is_default: bool = False,
    timeout_seconds: int = 60,
    max_retries: int = 2,
) -> dict[str, Any] | None:
    resolved_provider, resolved_kind, resolved_base_url = _resolve_llm_provider(provider, provider_kind, base_url)
    resolved_model = (model or OFFICIAL_LLM_PROVIDERS.get(resolved_provider, {}).get("default_model") or "").strip()
    if not resolved_model:
        raise ValueError("LLM model 不能为空")
    encrypted = encrypt_secret(api_key) if api_key and api_key.strip() else None
    with session_scope() as session:
        existing = session.execute(
            _sql("SELECT encrypted_api_key FROM llm_profiles WHERE id = :profile_id AND user_id = :user_id"),
            {"profile_id": profile_id, "user_id": user_id},
        ).mappings().one_or_none()
        if not existing:
            return None
        if is_default:
            _ensure_single_default(session, user_id, profile_id)
        row = session.execute(
            _sql(
                """
                UPDATE llm_profiles
                SET name = :name,
                    provider = :provider,
                    provider_kind = :provider_kind,
                    base_url = :base_url,
                    model = :model,
                    encrypted_api_key = :encrypted_api_key,
                    secret_version = :secret_version,
                    enabled = :enabled,
                    is_default = :is_default,
                    timeout_seconds = :timeout_seconds,
                    max_retries = :max_retries,
                    updated_at = now()
                WHERE id = :profile_id AND user_id = :user_id
                RETURNING *
                """
            ),
            {
                "profile_id": profile_id,
                "user_id": user_id,
                "name": name.strip() or resolved_provider,
                "provider": resolved_provider,
                "provider_kind": resolved_kind,
                "base_url": resolved_base_url,
                "model": resolved_model,
                "encrypted_api_key": encrypted or existing["encrypted_api_key"],
                "secret_version": SECRET_VERSION,
                "enabled": enabled,
                "is_default": is_default,
                "timeout_seconds": int(timeout_seconds),
                "max_retries": int(max_retries),
            },
        ).mappings().one()
    return _profile_public(row)


def set_default_llm_profile(*, user_id: int, profile_id: int) -> dict[str, Any] | None:
    with session_scope() as session:
        existing = session.execute(
            _sql("SELECT id FROM llm_profiles WHERE id = :profile_id AND user_id = :user_id"),
            {"profile_id": profile_id, "user_id": user_id},
        ).mappings().one_or_none()
        if not existing:
            return None
        _ensure_single_default(session, user_id, profile_id)
        row = session.execute(
            _sql(
                """
                UPDATE llm_profiles
                SET is_default = true, enabled = true, updated_at = now()
                WHERE id = :profile_id AND user_id = :user_id
                RETURNING *
                """
            ),
            {"profile_id": profile_id, "user_id": user_id},
        ).mappings().one()
    return _profile_public(row)


def delete_llm_profile(*, user_id: int, profile_id: int) -> bool:
    with session_scope() as session:
        row = session.execute(
            _sql(
                """
                DELETE FROM llm_profiles
                WHERE id = :profile_id AND user_id = :user_id
                RETURNING is_default
                """
            ),
            {"profile_id": profile_id, "user_id": user_id},
        ).mappings().one_or_none()
        if not row:
            return False
        if row["is_default"]:
            replacement = session.execute(
                _sql(
                    """
                    UPDATE llm_profiles
                    SET is_default = true, updated_at = now()
                    WHERE id = (
                        SELECT id FROM llm_profiles
                        WHERE user_id = :user_id AND enabled IS TRUE
                        ORDER BY id DESC LIMIT 1
                    )
                    RETURNING id
                    """
                ),
                {"user_id": user_id},
            ).mappings().one_or_none()
            _ = replacement
    return True


def _system_env_profile() -> dict[str, Any] | None:
    """System .env 兜底 profile(LLM_BASE_URL/API_KEY/MODEL 三件齐才可用·缺任一 → None)。
    恒 provider=ENV / provider_kind=SYSTEM / name="System .env" / id=None——audit/metering
    天然可见(兜底不静默·audit 行 provider=ENV + profile_id=null 即兜底证据)。"""
    if settings.llm_base_url and settings.llm_api_key and settings.llm_model:
        return {
            "id": None,
            "user_id": None,
            "name": "System .env",
            "provider": "ENV",
            "provider_kind": "SYSTEM",
            "base_url": settings.llm_base_url.rstrip("/"),
            "model": settings.llm_model,
            "api_key": settings.llm_api_key,
            "timeout_seconds": settings.llm_timeout_seconds,
            "max_retries": settings.llm_max_retries,
        }
    return None


def _is_admin_user(user_id: int) -> bool:
    row = fetch_one("SELECT role FROM app_users WHERE id = :id", {"id": int(user_id)})
    return bool(row) and str(row.get("role") or "").upper() == "ADMIN"


def get_llm_runtime_profile(user_id: int | None, profile_id: int | None = None) -> dict[str, Any] | None:
    # LLM-PROFILE-ADMIN-FALLBACK(裁定 79d4ca1·2026-07-14):修前仅 user_id=None 用 .env——
    # 盘前系统径带 admin user_id 却无个人 profile → 拿不到 LLM=全线降级(生产 bug 根因)。
    # 裁 B:仅 admin 兜底 System .env(house 5.5);非 admin 恒 None(租户隔离不变·不蹭系统 key);
    # 个人 profile 可用恒优先(admin 有个人也用个人)。
    if user_id is None:
        return _system_env_profile()
    where = "user_id = :user_id AND enabled IS TRUE"
    params: dict[str, Any] = {"user_id": user_id}
    if profile_id is not None:
        where += " AND id = :profile_id"
        params["profile_id"] = profile_id
    else:
        where += " AND is_default IS TRUE"
    row = fetch_one(
        f"""
        SELECT *
        FROM llm_profiles
        WHERE {where}
        ORDER BY is_default DESC, id DESC
        LIMIT 1
        """,
        params,
    )
    if not row:
        return _system_env_profile() if _is_admin_user(user_id) else None
    data = _row_dict(row)
    api_key = decrypt_secret(data.get("encrypted_api_key"))
    if not api_key:
        return _system_env_profile() if _is_admin_user(user_id) else None
    data["api_key"] = api_key
    return data


def assert_llm_profile_usable(user_id: int, profile_id: int | None) -> None:
    if profile_id is None:
        return
    row = fetch_one(
        """
        SELECT id
        FROM llm_profiles
        WHERE id = :profile_id
          AND user_id = :user_id
          AND enabled IS TRUE
        """,
        {"profile_id": profile_id, "user_id": user_id},
    )
    if not row:
        raise LookupError("LLM Profile 不存在、未启用或不属于当前用户")


def mark_llm_profile_test(
    *,
    user_id: int,
    profile_id: int,
    status: str,
    error_message: str | None = None,
) -> dict[str, Any] | None:
    row = fetch_one_returning(
        """
        UPDATE llm_profiles
        SET tested_at = now(), test_status = :status, test_error = :error_message, updated_at = now()
        WHERE id = :profile_id AND user_id = :user_id
        RETURNING *
        """,
        {
            "profile_id": profile_id,
            "user_id": user_id,
            "status": status,
            "error_message": redact_error(error_message),
        },
    )
    return _profile_public(row) if row else None


def record_external_call_audit(
    *,
    user_id: int | None,
    provider: str | None,
    profile_id: int | None,
    task_type: str,
    model: str | None,
    status: str,
    latency_ms: int | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    error_class: str | None = None,
    error_message: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    row = fetch_one_returning(
        """
        INSERT INTO external_call_audits (
            user_id, provider, profile_id, task_type, model, status, latency_ms,
            prompt_tokens, completion_tokens, total_tokens, error_class, error_message, metadata
        ) VALUES (
            :user_id, :provider, :profile_id, :task_type, :model, :status, :latency_ms,
            :prompt_tokens, :completion_tokens, :total_tokens, :error_class, :error_message, CAST(:metadata AS jsonb)
        )
        RETURNING *
        """,
        {
            "user_id": user_id,
            "provider": provider,
            "profile_id": profile_id,
            "task_type": task_type,
            "model": model,
            "status": status,
            "latency_ms": latency_ms,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "error_class": error_class,
            "error_message": redact_error(error_message),
            "metadata": _json(metadata),
        },
    )
    return _row_dict(row)


def list_external_call_audits(
    *,
    user_id: int | None,
    limit: int = 50,
    task_type: str | None = None,
    status: str | None = None,
    include_all_users: bool = False,
) -> list[dict[str, Any]]:
    if user_id is None and not include_all_users:
        raise ValueError("user_id is required unless include_all_users=True")
    where: list[str] = []
    params: dict[str, Any] = {"limit": limit}
    if not include_all_users:
        where.append("user_id = :user_id")
        params["user_id"] = user_id
    if task_type:
        where.append("task_type = :task_type")
        params["task_type"] = task_type
    if status:
        where.append("status = :status")
        params["status"] = status
    sql = "SELECT * FROM external_call_audits"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT :limit"
    if include_all_users:
        with db_role_context(DB_ROLE_BYPASS):
            rows = fetch_all(sql, params)
    else:
        rows = fetch_all(sql, params)
    return [_row_dict(row) for row in rows]
