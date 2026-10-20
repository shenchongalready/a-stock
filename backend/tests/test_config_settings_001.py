from __future__ import annotations

import pytest

from src.config.settings import (
    DEFAULT_POSTGRES_DSN,
    PROJECT_ROOT,
    get_settings,
    settings_sanitized_summary,
    validate_startup_settings,
)
from src.config.domain_env import validate_domain_config_environment


def _fresh_settings(monkeypatch: pytest.MonkeyPatch, **env: str):
    keys = {
        "APP_ENV",
        "CONFIG_SECRET_KEY",
        "DB_POOL_SIZE",
        "DB_MAX_OVERFLOW",
        "DB_POOL_TIMEOUT",
        "THREAD_POOL_TOKENS",
        "POSTGRES_DSN",
        "REDIS_URL",
    }
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    return get_settings()


def test_cs1_settings_defaults_and_group_mirrors(monkeypatch: pytest.MonkeyPatch) -> None:
    current = _fresh_settings(monkeypatch)

    assert current.postgres_dsn == DEFAULT_POSTGRES_DSN
    assert current.alembic_database_url == DEFAULT_POSTGRES_DSN
    assert current.db_pool_size == 10
    assert current.db_max_overflow == 20
    assert current.thread_pool_tokens == 30
    assert current.redis_url == "redis://127.0.0.1:6379/0"
    assert current.dramatiq_broker_url == "redis://127.0.0.1:6379/1"
    assert current.tushare_api_url == "https://tt.xiaodefa.cn"
    assert current.tushare_rate_per_minute == 180
    assert current.tushare_min_interval_seconds == 0
    assert current.tushare_parallel_workers == 12
    assert current.notify_default_channels == "local_log"
    assert current.object_storage_local_root == PROJECT_ROOT / "data/object_store"

    assert current.db is not None
    assert current.db.pool_size == current.db_pool_size
    assert current.db.max_overflow == current.db_max_overflow
    assert current.redis is not None
    assert current.redis.redis_url == current.redis_url
    assert current.tushare is not None
    assert current.tushare.parallel_workers == current.tushare_parallel_workers


def test_cs1_thread_pool_default_tracks_db_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    current = _fresh_settings(monkeypatch, DB_POOL_SIZE="4", DB_MAX_OVERFLOW="7")

    assert current.thread_pool_tokens == 11
    assert current.db is not None
    assert current.db.thread_pool_tokens == 11


def test_cs1_invalid_runtime_env_reports_field(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "0")
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="db_pool_size"):
        get_settings()


def test_cs1_invalid_url_env_reports_field(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "not-a-url")
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="redis_url"):
        get_settings()


def test_cs1_production_requires_config_secret_key(monkeypatch: pytest.MonkeyPatch) -> None:
    current = _fresh_settings(monkeypatch, APP_ENV="production", CONFIG_SECRET_KEY="prod-secret")
    assert current.app_env == "production"

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("CONFIG_SECRET_KEY", raising=False)
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="CONFIG_SECRET_KEY"):
        get_settings()


def test_cs2_startup_validation_fails_fast_with_clear_field(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_POOL_TIMEOUT", "0")
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="db_pool_timeout"):
        validate_startup_settings()


def test_cs2_sanitized_summary_does_not_log_secret_values(monkeypatch: pytest.MonkeyPatch) -> None:
    current = _fresh_settings(
        monkeypatch,
        CONFIG_SECRET_KEY="super-secret-config",
        LLM_API_KEY="llm-secret-key",
        TUSHARE_TOKEN="tushare-secret-token",
        OBJECT_STORAGE_ACCESS_KEY="object-access-secret",
        OBJECT_STORAGE_SECRET_KEY="object-secret-key",
        SMTP_PASSWORD="smtp-secret-password",
        PUSHPLUS_TOKEN="pushplus-secret-token",
        SERVERCHAN_SEND_KEY="serverchan-secret-key",
        WECOM_WEBHOOK_URL="https://example.com/wecom-secret",
    )

    summary = settings_sanitized_summary(current)
    rendered = repr(summary)

    assert summary["app"]["config_secret_key_configured"] is True
    assert summary["llm"]["api_key_configured"] is True
    assert summary["tushare"]["token_configured"] is True
    assert summary["object_storage"]["secret_key_configured"] is True
    for secret in (
        "super-secret-config",
        "llm-secret-key",
        "tushare-secret-token",
        "object-access-secret",
        "object-secret-key",
        "smtp-secret-password",
        "pushplus-secret-token",
        "serverchan-secret-key",
        "wecom-secret",
    ):
        assert secret not in rendered


def test_cs2_main_startup_hooks_validate_configuration() -> None:
    source = (PROJECT_ROOT / "src/main.py").read_text(encoding="utf-8")

    assert "validate_startup_settings()" in source
    assert "settings_sanitized_summary(current)" in source
    assert "_validate_startup_configuration()" in source[source.index("async def lifespan") :]


@pytest.mark.parametrize(
    ("module_name", "env_name", "bad_value", "message"),
    [
        ("src.config.factor_anchors", "FACTOR_EVENT_POSITIVE_SCORE", "101", "between 0 and 100"),
        ("src.config.decision_thresholds", "POSITION_BASE_TARGET_EQUITY", "-0.1", ">= 0"),
        ("src.config.factor_anchors", "FACTOR_DATA_QUALITY_STALE_DAYS", "0", "> 0"),
        ("src.config.signal_thresholds", "SIGNAL_DRAGON_TIGER_NET_BUY_HIGH", "-1", ">= 0"),
    ],
)
def test_cs3_domain_config_rejects_illegal_env_overrides(
    monkeypatch: pytest.MonkeyPatch,
    module_name: str,
    env_name: str,
    bad_value: str,
    message: str,
) -> None:
    monkeypatch.setenv(env_name, bad_value)
    with pytest.raises(ValueError, match=message) as exc_info:
        validate_domain_config_environment(reload_modules=True, modules=(module_name,))
    assert env_name in str(exc_info.value)

    monkeypatch.delenv(env_name, raising=False)
    validate_domain_config_environment(reload_modules=True, modules=(module_name,))
