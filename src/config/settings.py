import os
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POSTGRES_DSN = "postgresql+psycopg://a_stock:a_stock_dev_password@127.0.0.1:5432/a_stock"
_BOOL_TRUE = {"1", "true", "yes", "on"}
_BOOL_FALSE = {"0", "false", "no", "off"}


def resolve_project_path(path: str | Path) -> Path:
    candidate = Path(path)
    if candidate.is_absolute():
        return candidate
    return PROJECT_ROOT / candidate


def project_relative_path(path: str | Path) -> str:
    """Return a portable path string relative to the project root when possible."""
    candidate = Path(path)
    try:
        if not candidate.is_absolute():
            candidate = resolve_project_path(candidate)
        return candidate.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        return candidate.as_posix()


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(PROJECT_ROOT / ".env")


def _env(name: str, default: str | None = "") -> str | None:
    return os.getenv(name, default)


def _validate_url(value: str, *, field_name: str, schemes: set[str] | None = None, optional: bool = False) -> str:
    if value == "":
        if optional:
            return value
        raise ValueError(f"{field_name} must not be empty")
    parsed = urlparse(value)
    if not parsed.scheme:
        raise ValueError(f"{field_name} must be a URL/DSN with a scheme")
    if schemes and parsed.scheme not in schemes:
        expected = ", ".join(sorted(schemes))
        raise ValueError(f"{field_name} scheme must be one of: {expected}")
    if parsed.scheme not in {"sqlite"} and not parsed.netloc:
        raise ValueError(f"{field_name} must include host/authority")
    return value


def _validate_positive(value: int | float, *, field_name: str) -> int | float:
    if value <= 0:
        raise ValueError(f"{field_name} must be > 0")
    return value


def _validate_non_negative(value: int | float, *, field_name: str) -> int | float:
    if value < 0:
        raise ValueError(f"{field_name} must be >= 0")
    return value


class SettingsGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class DBSettings(SettingsGroup):
    postgres_dsn: str
    alembic_database_url: str
    pool_size: int
    max_overflow: int
    pool_timeout: float
    pool_recycle: int
    thread_pool_tokens: int

    @field_validator("postgres_dsn", "alembic_database_url")
    @classmethod
    def _postgres_dsn(cls, value: str) -> str:
        return _validate_url(value, field_name="postgres DSN", schemes={"postgresql", "postgresql+psycopg"})

    @field_validator("pool_size", "pool_timeout", "pool_recycle", "thread_pool_tokens")
    @classmethod
    def _positive(cls, value: int | float) -> int | float:
        return _validate_positive(value, field_name="db pool/runtime setting")

    @field_validator("max_overflow")
    @classmethod
    def _max_overflow(cls, value: int) -> int:
        return int(_validate_non_negative(value, field_name="db max_overflow"))


class RedisSettings(SettingsGroup):
    redis_url: str
    dramatiq_broker_url: str

    @field_validator("redis_url", "dramatiq_broker_url")
    @classmethod
    def _redis_url(cls, value: str) -> str:
        return _validate_url(value, field_name="redis URL", schemes={"redis", "rediss"})


class AppSettings(SettingsGroup):
    app_name: str
    app_env: str
    app_debug: bool
    config_secret_key: str
    cors_allowed_origins: str
    log_level: str

    @field_validator("app_name", "app_env")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("app_name/app_env must not be empty")
        return value


class LLMSettings(SettingsGroup):
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout_seconds: int = 60
    max_retries: int = 2

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str) -> str:
        return _validate_url(value, field_name="LLM_BASE_URL", optional=True)

    @field_validator("timeout_seconds")
    @classmethod
    def _timeout(cls, value: int) -> int:
        return int(_validate_positive(value, field_name="LLM_TIMEOUT_SECONDS"))

    @field_validator("max_retries")
    @classmethod
    def _retries(cls, value: int) -> int:
        return int(_validate_non_negative(value, field_name="LLM_MAX_RETRIES"))


class TushareSettings(SettingsGroup):
    token: str = ""
    api_url: str = "https://tt.xiaodefa.cn"
    rate_per_minute: int = 180
    min_interval_seconds: float = 0
    parallel_workers: int = 12
    verify_token_url: str = "https://tt.xiaodefa.cn/dataapi/sdk-event"
    mcp_url: str = ""

    @field_validator("api_url", "verify_token_url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        return _validate_url(value, field_name="Tushare URL", schemes={"http", "https"})

    @field_validator("mcp_url")
    @classmethod
    def _optional_http_url(cls, value: str) -> str:
        return _validate_url(value, field_name="TUSHARE_MCP_URL", schemes={"http", "https"}, optional=True)

    @field_validator("rate_per_minute", "parallel_workers")
    @classmethod
    def _positive_int(cls, value: int) -> int:
        return int(_validate_positive(value, field_name="Tushare integer setting"))

    @field_validator("min_interval_seconds")
    @classmethod
    def _non_negative_float(cls, value: float) -> float:
        return float(_validate_non_negative(value, field_name="TUSHARE_MIN_INTERVAL_SECONDS"))


class NotificationSettings(SettingsGroup):
    default_channels: str = "local_log"
    max_retries: int = 2
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_use_ssl: bool = True
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    pushplus_token: str = ""
    serverchan_send_key: str = ""
    wecom_webhook_url: str = ""

    @field_validator("max_retries")
    @classmethod
    def _retries(cls, value: int) -> int:
        return int(_validate_non_negative(value, field_name="NOTIFY_MAX_RETRIES"))

    @field_validator("smtp_port")
    @classmethod
    def _smtp_port(cls, value: int) -> int:
        if value < 1 or value > 65535:
            raise ValueError("SMTP_PORT must be between 1 and 65535")
        return value

    @field_validator("wecom_webhook_url")
    @classmethod
    def _webhook(cls, value: str) -> str:
        return _validate_url(value, field_name="WECOM_WEBHOOK_URL", schemes={"http", "https"}, optional=True)


class ObjectStorageSettings(SettingsGroup):
    backend: str = "local"
    local_root: Path = Field(default_factory=lambda: resolve_project_path("data/object_store"))
    bucket: str = "a-stock"
    endpoint_url: str = ""
    region: str = "us-east-1"
    access_key: str = ""
    secret_key: str = ""

    @field_validator("backend")
    @classmethod
    def _backend(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("OBJECT_STORAGE_BACKEND must not be empty")
        return value

    @field_validator("local_root", mode="before")
    @classmethod
    def _local_root(cls, value: str | Path) -> Path:
        return resolve_project_path(value)

    @field_validator("endpoint_url")
    @classmethod
    def _endpoint_url(cls, value: str) -> str:
        return _validate_url(value, field_name="OBJECT_STORAGE_ENDPOINT_URL", schemes={"http", "https"}, optional=True)


class ExternalApiSettings(SettingsGroup):
    clickhouse_dsn: str = ""


class AlertSettings(SettingsGroup):
    major_negative_level_weights: str = (
        '{"CRITICAL":1.0,"HIGH":1.0,"DIRECT":1.0,'
        '"MEDIUM":0.6,"SECONDARY":0.6,'
        '"LOW":0.3,"WEAK":0.3,"UNKNOWN":0.3}'
    )
    major_negative_severity_threshold: float = 0.6
    major_negative_lookback_days: int = 5

    @field_validator("major_negative_severity_threshold")
    @classmethod
    def _severity(cls, value: float) -> float:
        if value < 0 or value > 1:
            raise ValueError("ALERT_MAJOR_NEGATIVE_SEVERITY_THRESHOLD must be between 0 and 1")
        return value

    @field_validator("major_negative_lookback_days")
    @classmethod
    def _lookback(cls, value: int) -> int:
        return int(_validate_positive(value, field_name="ALERT_MAJOR_NEGATIVE_LOOKBACK_DAYS"))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=False)

    app_name: str = "A股智能投研系统"
    app_env: str = "development"
    app_debug: bool = True
    postgres_dsn: str = DEFAULT_POSTGRES_DSN
    alembic_database_url: str = DEFAULT_POSTGRES_DSN
    rls_enforce: bool = False
    # ST-4(修复车D):安全开关收进 settings(启动读定·非法值 pydantic 启动即炸=fail-loud)
    auth_enabled: bool = True
    postgres_app_password: str = ""
    postgres_job_password: str = ""
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: float = 10.0
    db_pool_recycle: int = 1800
    thread_pool_tokens: int | None = None
    redis_url: str = "redis://127.0.0.1:6379/0"
    dramatiq_broker_url: str = "redis://127.0.0.1:6379/1"
    cache_redis_connect_timeout_seconds: float = 0.150
    cache_redis_read_timeout_seconds: float = 0.250
    cache_redis_pool_wait_timeout_seconds: float = 0.050
    cache_redis_total_timeout_seconds: float = 0.300
    cache_redis_max_retries: int = 0
    broker_redis_connect_timeout_seconds: float = 0.150
    broker_redis_read_timeout_seconds: float = 0.500
    broker_redis_pool_wait_timeout_seconds: float = 0.100
    broker_redis_total_timeout_seconds: float = 0.750
    broker_redis_max_retries: int = 0
    config_secret_key: str = ""
    cors_allowed_origins: str = "http://127.0.0.1:5173,http://localhost:5173"
    upload_max_bytes: int = 20 * 1024 * 1024
    upload_transport_limit: int | None = None
    pdf_download_max_bytes: int = 20 * 1024 * 1024
    pdf_parse_timeout_seconds: int = 30
    pdf_parse_max_document_pages: int = 200
    pdf_parse_max_chars: int = 100_000
    pdf_parse_memory_limit_bytes: int = 512 * 1024 * 1024
    pdf_parse_max_concurrency: int = 2
    pdf_resource_success_ttl_seconds: int = 24 * 60 * 60
    pdf_parse_success_ttl_seconds: int = 24 * 60 * 60
    pdf_singleflight_lock_ttl_seconds: int = 120
    account_trade_amount_tolerance_ratio: float = 0.005
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_seconds: int = 60
    llm_max_retries: int = 2
    tushare_token: str = ""
    tushare_api_url: str = "https://tt.xiaodefa.cn"
    tushare_rate_per_minute: int = 180
    tushare_min_interval_seconds: float = 0
    tushare_parallel_workers: int = 12
    tushare_verify_token_url: str = "https://tt.xiaodefa.cn/dataapi/sdk-event"
    tushare_mcp_url: str = ""
    tushare_transport_connect_timeout_seconds: float = 0.300
    tushare_transport_read_timeout_seconds: float = 1.500
    tushare_transport_pool_wait_timeout_seconds: float = 0.100
    tushare_transport_total_timeout_seconds: float = 3.000
    tushare_transport_max_attempts: int = 2
    tushare_half_open_lock_seconds: int = 5
    tushare_local_failure_cooldown_seconds: int = 30
    market_backfill_years: int = 3
    log_level: str = "INFO"
    notify_default_channels: str = "local_log"
    notify_max_retries: int = 2
    object_storage_backend: str = "local"
    object_storage_local_root: Path = Field(default_factory=lambda: resolve_project_path("data/object_store"))
    object_storage_bucket: str = "a-stock"
    object_storage_endpoint_url: str = ""
    object_storage_region: str = "us-east-1"
    object_storage_access_key: str = ""
    object_storage_secret_key: str = ""
    s3_control_connect_timeout_seconds: float = 0.200
    s3_control_read_timeout_seconds: float = 0.500
    s3_control_pool_wait_timeout_seconds: float = 0.100
    s3_control_total_timeout_seconds: float = 0.800
    s3_control_max_retries: int = 0
    s3_stream_connect_timeout_seconds: float = 0.200
    s3_stream_read_idle_timeout_seconds: float = 0.500
    s3_stream_pool_wait_timeout_seconds: float = 0.100
    s3_stream_max_retries: int = 0
    s3_max_active_operations: int = 8
    gdelt_connect_timeout_seconds: float = 0.200
    gdelt_read_timeout_seconds: float = 0.500
    gdelt_pool_wait_timeout_seconds: float = 0.100
    gdelt_total_timeout_seconds: float = 0.750
    gdelt_max_retries: int = 0
    gdelt_health_total_timeout_seconds: float = 1.500
    gdelt_circuit_open_seconds: int = 30
    gdelt_half_open_lock_seconds: int = 2
    clickhouse_dsn: str = ""
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_use_ssl: bool = True
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""
    pushplus_token: str = ""
    serverchan_send_key: str = ""
    wecom_webhook_url: str = ""
    alert_major_negative_level_weights: str = (
        '{"CRITICAL":1.0,"HIGH":1.0,"DIRECT":1.0,'
        '"MEDIUM":0.6,"SECONDARY":0.6,'
        '"LOW":0.3,"WEAK":0.3,"UNKNOWN":0.3}'
    )
    alert_major_negative_severity_threshold: float = 0.6
    alert_major_negative_lookback_days: int = 5

    db: DBSettings | None = None
    redis: RedisSettings | None = None
    app: AppSettings | None = None
    llm: LLMSettings | None = None
    tushare: TushareSettings | None = None
    notifications: NotificationSettings | None = None
    object_storage: ObjectStorageSettings | None = None
    external_apis: ExternalApiSettings | None = None
    alerts: AlertSettings | None = None

    @field_validator("app_name", "app_env")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("postgres_dsn", "alembic_database_url")
    @classmethod
    def _postgres_dsn(cls, value: str) -> str:
        return _validate_url(value, field_name="POSTGRES_DSN", schemes={"postgresql", "postgresql+psycopg"})

    @field_validator("redis_url", "dramatiq_broker_url")
    @classmethod
    def _redis_url(cls, value: str) -> str:
        return _validate_url(value, field_name="REDIS_URL", schemes={"redis", "rediss"})

    @field_validator("llm_base_url")
    @classmethod
    def _llm_url(cls, value: str) -> str:
        return _validate_url(value, field_name="LLM_BASE_URL", optional=True)

    @field_validator("tushare_api_url", "tushare_verify_token_url")
    @classmethod
    def _tushare_url(cls, value: str) -> str:
        return _validate_url(value, field_name="Tushare URL", schemes={"http", "https"})

    @field_validator("tushare_mcp_url", "object_storage_endpoint_url", "wecom_webhook_url")
    @classmethod
    def _optional_http_url(cls, value: str) -> str:
        return _validate_url(value, field_name="optional HTTP URL", schemes={"http", "https"}, optional=True)

    @field_validator("object_storage_local_root", mode="before")
    @classmethod
    def _object_storage_path(cls, value: str | Path) -> Path:
        return resolve_project_path(value)

    @field_validator(
        "db_pool_size",
        "db_pool_timeout",
        "db_pool_recycle",
        "llm_timeout_seconds",
        "tushare_rate_per_minute",
        "tushare_parallel_workers",
        "market_backfill_years",
        "upload_max_bytes",
        "pdf_download_max_bytes",
        "pdf_parse_timeout_seconds",
        "pdf_parse_max_document_pages",
        "pdf_parse_max_chars",
        "pdf_parse_memory_limit_bytes",
        "pdf_parse_max_concurrency",
        "pdf_resource_success_ttl_seconds",
        "pdf_parse_success_ttl_seconds",
        "pdf_singleflight_lock_ttl_seconds",
        "cache_redis_connect_timeout_seconds",
        "cache_redis_read_timeout_seconds",
        "cache_redis_pool_wait_timeout_seconds",
        "cache_redis_total_timeout_seconds",
        "broker_redis_connect_timeout_seconds",
        "broker_redis_read_timeout_seconds",
        "broker_redis_pool_wait_timeout_seconds",
        "broker_redis_total_timeout_seconds",
        "tushare_transport_connect_timeout_seconds",
        "tushare_transport_read_timeout_seconds",
        "tushare_transport_pool_wait_timeout_seconds",
        "tushare_transport_total_timeout_seconds",
        "tushare_half_open_lock_seconds",
        "tushare_local_failure_cooldown_seconds",
        "s3_control_connect_timeout_seconds",
        "s3_control_read_timeout_seconds",
        "s3_control_pool_wait_timeout_seconds",
        "s3_control_total_timeout_seconds",
        "s3_stream_connect_timeout_seconds",
        "s3_stream_read_idle_timeout_seconds",
        "s3_stream_pool_wait_timeout_seconds",
        "s3_max_active_operations",
        "gdelt_connect_timeout_seconds",
        "gdelt_read_timeout_seconds",
        "gdelt_pool_wait_timeout_seconds",
        "gdelt_total_timeout_seconds",
        "gdelt_health_total_timeout_seconds",
        "gdelt_circuit_open_seconds",
        "gdelt_half_open_lock_seconds",
    )
    @classmethod
    def _positive_number(cls, value: int | float) -> int | float:
        return _validate_positive(value, field_name="positive runtime setting")

    @field_validator("upload_transport_limit")
    @classmethod
    def _optional_positive_number(cls, value: int | None) -> int | None:
        if value is None:
            return None
        return int(_validate_positive(value, field_name="UPLOAD_TRANSPORT_LIMIT"))

    @field_validator("account_trade_amount_tolerance_ratio")
    @classmethod
    def _trade_amount_tolerance(cls, value: float) -> float:
        return float(_validate_non_negative(value, field_name="ACCOUNT_TRADE_AMOUNT_TOLERANCE_RATIO"))

    @field_validator(
        "db_max_overflow",
        "llm_max_retries",
        "tushare_min_interval_seconds",
        "notify_max_retries",
        "cache_redis_max_retries",
        "broker_redis_max_retries",
        "s3_control_max_retries",
        "s3_stream_max_retries",
        "gdelt_max_retries",
    )
    @classmethod
    def _non_negative_number(cls, value: int | float) -> int | float:
        return _validate_non_negative(value, field_name="non-negative runtime setting")

    @field_validator("smtp_port")
    @classmethod
    def _smtp_port(cls, value: int) -> int:
        if value < 1 or value > 65535:
            raise ValueError("SMTP_PORT must be between 1 and 65535")
        return value

    @field_validator("alert_major_negative_severity_threshold")
    @classmethod
    def _alert_severity(cls, value: float) -> float:
        if value < 0 or value > 1:
            raise ValueError("ALERT_MAJOR_NEGATIVE_SEVERITY_THRESHOLD must be between 0 and 1")
        return value

    @field_validator("alert_major_negative_lookback_days")
    @classmethod
    def _alert_lookback(cls, value: int) -> int:
        return int(_validate_positive(value, field_name="ALERT_MAJOR_NEGATIVE_LOOKBACK_DAYS"))

    @model_validator(mode="after")
    def _build_groups_and_cross_validate(self) -> "Settings":
        retry_fields = {
            "CACHE_REDIS_MAX_RETRIES": self.cache_redis_max_retries,
            "BROKER_REDIS_MAX_RETRIES": self.broker_redis_max_retries,
            "S3_CONTROL_MAX_RETRIES": self.s3_control_max_retries,
            "S3_STREAM_MAX_RETRIES": self.s3_stream_max_retries,
            "GDELT_MAX_RETRIES": self.gdelt_max_retries,
        }
        nonzero_retry = [name for name, value in retry_fields.items() if int(value) != 0]
        if nonzero_retry:
            raise ValueError(f"{', '.join(nonzero_retry)} must be 0")
        if int(self.tushare_transport_max_attempts) < 1 or int(self.tushare_transport_max_attempts) > 2:
            raise ValueError("TUSHARE_TRANSPORT_MAX_ATTEMPTS must be between 1 and 2")
        if self.thread_pool_tokens is None:
            self.thread_pool_tokens = self.db_pool_size + self.db_max_overflow
        else:
            self.thread_pool_tokens = int(_validate_positive(self.thread_pool_tokens, field_name="THREAD_POOL_TOKENS"))

        if self.app_env.lower() == "production" and not self.config_secret_key:
            raise ValueError("CONFIG_SECRET_KEY is required when APP_ENV=production")

        self.db = DBSettings(
            postgres_dsn=self.postgres_dsn,
            alembic_database_url=self.alembic_database_url,
            pool_size=self.db_pool_size,
            max_overflow=self.db_max_overflow,
            pool_timeout=self.db_pool_timeout,
            pool_recycle=self.db_pool_recycle,
            thread_pool_tokens=self.thread_pool_tokens,
        )
        self.redis = RedisSettings(redis_url=self.redis_url, dramatiq_broker_url=self.dramatiq_broker_url)
        self.app = AppSettings(
            app_name=self.app_name,
            app_env=self.app_env,
            app_debug=self.app_debug,
            config_secret_key=self.config_secret_key,
            cors_allowed_origins=self.cors_allowed_origins,
            log_level=self.log_level,
        )
        self.llm = LLMSettings(
            base_url=self.llm_base_url,
            api_key=self.llm_api_key,
            model=self.llm_model,
            timeout_seconds=self.llm_timeout_seconds,
            max_retries=self.llm_max_retries,
        )
        self.tushare = TushareSettings(
            token=self.tushare_token,
            api_url=self.tushare_api_url,
            rate_per_minute=self.tushare_rate_per_minute,
            min_interval_seconds=self.tushare_min_interval_seconds,
            parallel_workers=self.tushare_parallel_workers,
            verify_token_url=self.tushare_verify_token_url,
            mcp_url=self.tushare_mcp_url,
        )
        self.notifications = NotificationSettings(
            default_channels=self.notify_default_channels,
            max_retries=self.notify_max_retries,
            smtp_host=self.smtp_host,
            smtp_port=self.smtp_port,
            smtp_use_ssl=self.smtp_use_ssl,
            smtp_username=self.smtp_username,
            smtp_password=self.smtp_password,
            smtp_from=self.smtp_from,
            smtp_to=self.smtp_to,
            pushplus_token=self.pushplus_token,
            serverchan_send_key=self.serverchan_send_key,
            wecom_webhook_url=self.wecom_webhook_url,
        )
        self.object_storage = ObjectStorageSettings(
            backend=self.object_storage_backend,
            local_root=self.object_storage_local_root,
            bucket=self.object_storage_bucket,
            endpoint_url=self.object_storage_endpoint_url,
            region=self.object_storage_region,
            access_key=self.object_storage_access_key,
            secret_key=self.object_storage_secret_key,
        )
        self.external_apis = ExternalApiSettings(
            clickhouse_dsn=self.clickhouse_dsn,
        )
        self.alerts = AlertSettings(
            major_negative_level_weights=self.alert_major_negative_level_weights,
            major_negative_severity_threshold=self.alert_major_negative_severity_threshold,
            major_negative_lookback_days=self.alert_major_negative_lookback_days,
        )
        return self


def _settings_values_from_env() -> dict[str, Any]:
    db_pool_size = _env("DB_POOL_SIZE", "10")
    db_max_overflow = _env("DB_MAX_OVERFLOW", "20")
    thread_pool_tokens = _env("THREAD_POOL_TOKENS", None)
    return {
        "app_name": _env("APP_NAME", "A股智能投研系统"),
        "app_env": _env("APP_ENV", "development"),
        "app_debug": _env("APP_DEBUG", "true"),
        "postgres_dsn": _env("POSTGRES_DSN", DEFAULT_POSTGRES_DSN),
        "alembic_database_url": _env("ALEMBIC_DATABASE_URL", _env("POSTGRES_DSN", DEFAULT_POSTGRES_DSN)),
        "rls_enforce": _env("RLS_ENFORCE", "false"),
        "auth_enabled": _env("AUTH_ENABLED", "true"),
        "postgres_app_password": _env("POSTGRES_APP_PASSWORD", ""),
        "postgres_job_password": _env("POSTGRES_JOB_PASSWORD", ""),
        "db_pool_size": db_pool_size,
        "db_max_overflow": db_max_overflow,
        "db_pool_timeout": _env("DB_POOL_TIMEOUT", "10"),
        "db_pool_recycle": _env("DB_POOL_RECYCLE", "1800"),
        "thread_pool_tokens": thread_pool_tokens,
        "redis_url": _env("REDIS_URL", "redis://127.0.0.1:6379/0"),
        "dramatiq_broker_url": _env("DRAMATIQ_BROKER_URL", "redis://127.0.0.1:6379/1"),
        "cache_redis_connect_timeout_seconds": _env("CACHE_REDIS_CONNECT_TIMEOUT_SECONDS", "0.150"),
        "cache_redis_read_timeout_seconds": _env("CACHE_REDIS_READ_TIMEOUT_SECONDS", "0.250"),
        "cache_redis_pool_wait_timeout_seconds": _env("CACHE_REDIS_POOL_WAIT_TIMEOUT_SECONDS", "0.050"),
        "cache_redis_total_timeout_seconds": _env("CACHE_REDIS_TOTAL_TIMEOUT_SECONDS", "0.300"),
        "cache_redis_max_retries": _env("CACHE_REDIS_MAX_RETRIES", "0"),
        "broker_redis_connect_timeout_seconds": _env("BROKER_REDIS_CONNECT_TIMEOUT_SECONDS", "0.150"),
        "broker_redis_read_timeout_seconds": _env("BROKER_REDIS_READ_TIMEOUT_SECONDS", "0.500"),
        "broker_redis_pool_wait_timeout_seconds": _env("BROKER_REDIS_POOL_WAIT_TIMEOUT_SECONDS", "0.100"),
        "broker_redis_total_timeout_seconds": _env("BROKER_REDIS_TOTAL_TIMEOUT_SECONDS", "0.750"),
        "broker_redis_max_retries": _env("BROKER_REDIS_MAX_RETRIES", "0"),
        "config_secret_key": _env("CONFIG_SECRET_KEY", ""),
        "cors_allowed_origins": _env("CORS_ALLOWED_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173"),
        "upload_max_bytes": _env("UPLOAD_MAX_BYTES", str(20 * 1024 * 1024)),
        "upload_transport_limit": _env("UPLOAD_TRANSPORT_LIMIT", None),
        "pdf_download_max_bytes": _env("PDF_DOWNLOAD_MAX_BYTES", str(20 * 1024 * 1024)),
        "pdf_parse_timeout_seconds": _env("PDF_PARSE_TIMEOUT_SECONDS", "30"),
        "pdf_parse_max_document_pages": _env("PDF_PARSE_MAX_DOCUMENT_PAGES", "200"),
        "pdf_parse_max_chars": _env("PDF_PARSE_MAX_CHARS", "100000"),
        "pdf_parse_memory_limit_bytes": _env("PDF_PARSE_MEMORY_LIMIT_BYTES", str(512 * 1024 * 1024)),
        "pdf_parse_max_concurrency": _env("PDF_PARSE_MAX_CONCURRENCY", "2"),
        "pdf_resource_success_ttl_seconds": _env("PDF_RESOURCE_SUCCESS_TTL_SECONDS", str(24 * 60 * 60)),
        "pdf_parse_success_ttl_seconds": _env("PDF_PARSE_SUCCESS_TTL_SECONDS", str(24 * 60 * 60)),
        "pdf_singleflight_lock_ttl_seconds": _env("PDF_SINGLEFLIGHT_LOCK_TTL_SECONDS", "120"),
        "account_trade_amount_tolerance_ratio": _env("ACCOUNT_TRADE_AMOUNT_TOLERANCE_RATIO", "0.005"),
        "llm_base_url": _env("LLM_BASE_URL", ""),
        "llm_api_key": _env("LLM_API_KEY", ""),
        "llm_model": _env("LLM_MODEL", ""),
        "llm_timeout_seconds": _env("LLM_TIMEOUT_SECONDS", "60"),
        "llm_max_retries": _env("LLM_MAX_RETRIES", "2"),
        "tushare_token": _env("TUSHARE_TOKEN", ""),
        "tushare_api_url": _env("TUSHARE_API_URL", "https://tt.xiaodefa.cn"),
        "tushare_rate_per_minute": _env("TUSHARE_RATE_PER_MINUTE", "180"),
        "tushare_min_interval_seconds": _env("TUSHARE_MIN_INTERVAL_SECONDS", "0"),
        "tushare_parallel_workers": _env("TUSHARE_PARALLEL_WORKERS", "12"),
        "tushare_verify_token_url": _env("TUSHARE_VERIFY_TOKEN_URL", "https://tt.xiaodefa.cn/dataapi/sdk-event"),
        "tushare_mcp_url": _env("TUSHARE_MCP_URL", ""),
        "tushare_transport_connect_timeout_seconds": _env("TUSHARE_TRANSPORT_CONNECT_TIMEOUT_SECONDS", "0.300"),
        "tushare_transport_read_timeout_seconds": _env("TUSHARE_TRANSPORT_READ_TIMEOUT_SECONDS", "1.500"),
        "tushare_transport_pool_wait_timeout_seconds": _env("TUSHARE_TRANSPORT_POOL_WAIT_TIMEOUT_SECONDS", "0.100"),
        "tushare_transport_total_timeout_seconds": _env("TUSHARE_TRANSPORT_TOTAL_TIMEOUT_SECONDS", "3.000"),
        "tushare_transport_max_attempts": _env("TUSHARE_TRANSPORT_MAX_ATTEMPTS", "2"),
        "tushare_half_open_lock_seconds": _env("TUSHARE_HALF_OPEN_LOCK_SECONDS", "5"),
        "tushare_local_failure_cooldown_seconds": _env("TUSHARE_LOCAL_FAILURE_COOLDOWN_SECONDS", "30"),
        "market_backfill_years": _env("MARKET_BACKFILL_YEARS", "3"),
        "log_level": _env("LOG_LEVEL", "INFO"),
        "notify_default_channels": _env("NOTIFY_DEFAULT_CHANNELS", "local_log"),
        "notify_max_retries": _env("NOTIFY_MAX_RETRIES", "2"),
        "object_storage_backend": _env("OBJECT_STORAGE_BACKEND", "local"),
        "object_storage_local_root": _env("OBJECT_STORAGE_LOCAL_ROOT", "data/object_store"),
        "object_storage_bucket": _env("OBJECT_STORAGE_BUCKET", "a-stock"),
        "object_storage_endpoint_url": _env("OBJECT_STORAGE_ENDPOINT_URL", ""),
        "object_storage_region": _env("OBJECT_STORAGE_REGION", "us-east-1"),
        "object_storage_access_key": _env("OBJECT_STORAGE_ACCESS_KEY", ""),
        "object_storage_secret_key": _env("OBJECT_STORAGE_SECRET_KEY", ""),
        "s3_control_connect_timeout_seconds": _env("S3_CONTROL_CONNECT_TIMEOUT_SECONDS", "0.200"),
        "s3_control_read_timeout_seconds": _env("S3_CONTROL_READ_TIMEOUT_SECONDS", "0.500"),
        "s3_control_pool_wait_timeout_seconds": _env("S3_CONTROL_POOL_WAIT_TIMEOUT_SECONDS", "0.100"),
        "s3_control_total_timeout_seconds": _env("S3_CONTROL_TOTAL_TIMEOUT_SECONDS", "0.800"),
        "s3_control_max_retries": _env("S3_CONTROL_MAX_RETRIES", "0"),
        "s3_stream_connect_timeout_seconds": _env("S3_STREAM_CONNECT_TIMEOUT_SECONDS", "0.200"),
        "s3_stream_read_idle_timeout_seconds": _env("S3_STREAM_READ_IDLE_TIMEOUT_SECONDS", "0.500"),
        "s3_stream_pool_wait_timeout_seconds": _env("S3_STREAM_POOL_WAIT_TIMEOUT_SECONDS", "0.100"),
        "s3_stream_max_retries": _env("S3_STREAM_MAX_RETRIES", "0"),
        "s3_max_active_operations": _env("S3_MAX_ACTIVE_OPERATIONS", "8"),
        "gdelt_connect_timeout_seconds": _env("GDELT_CONNECT_TIMEOUT_SECONDS", "0.200"),
        "gdelt_read_timeout_seconds": _env("GDELT_READ_TIMEOUT_SECONDS", "0.500"),
        "gdelt_pool_wait_timeout_seconds": _env("GDELT_POOL_WAIT_TIMEOUT_SECONDS", "0.100"),
        "gdelt_total_timeout_seconds": _env("GDELT_TOTAL_TIMEOUT_SECONDS", "0.750"),
        "gdelt_max_retries": _env("GDELT_MAX_RETRIES", "0"),
        "gdelt_health_total_timeout_seconds": _env("GDELT_HEALTH_TOTAL_TIMEOUT_SECONDS", "1.500"),
        "gdelt_circuit_open_seconds": _env("GDELT_CIRCUIT_OPEN_SECONDS", "30"),
        "gdelt_half_open_lock_seconds": _env("GDELT_HALF_OPEN_LOCK_SECONDS", "2"),
        "clickhouse_dsn": _env("CLICKHOUSE_DSN", ""),
        "smtp_host": _env("SMTP_HOST", ""),
        "smtp_port": _env("SMTP_PORT", "465"),
        "smtp_use_ssl": _env("SMTP_USE_SSL", "true"),
        "smtp_username": _env("SMTP_USERNAME", ""),
        "smtp_password": _env("SMTP_PASSWORD", ""),
        "smtp_from": _env("SMTP_FROM", ""),
        "smtp_to": _env("SMTP_TO", ""),
        "pushplus_token": _env("PUSHPLUS_TOKEN", ""),
        "serverchan_send_key": _env("SERVERCHAN_SEND_KEY", ""),
        "wecom_webhook_url": _env("WECOM_WEBHOOK_URL", ""),
        "alert_major_negative_level_weights": _env(
            "ALERT_MAJOR_NEGATIVE_LEVEL_WEIGHTS",
            '{"CRITICAL":1.0,"HIGH":1.0,"DIRECT":1.0,'
            '"MEDIUM":0.6,"SECONDARY":0.6,'
            '"LOW":0.3,"WEAK":0.3,"UNKNOWN":0.3}',
        ),
        "alert_major_negative_severity_threshold": _env("ALERT_MAJOR_NEGATIVE_SEVERITY_THRESHOLD", "0.6"),
        "alert_major_negative_lookback_days": _env("ALERT_MAJOR_NEGATIVE_LOOKBACK_DAYS", "5"),
    }


def format_settings_error(exc: ValidationError | ValueError) -> str:
    if isinstance(exc, ValidationError):
        parts = []
        for error in exc.errors():
            loc = ".".join(str(item) for item in error.get("loc", ())) or "<settings>"
            parts.append(f"{loc}: {error.get('msg')}")
        return "; ".join(parts)
    return str(exc)


def validate_startup_settings(current: Settings | None = None) -> Settings:
    """Trigger typed settings validation during application startup."""
    from src.config.domain_env import validate_domain_config_environment

    cfg = current or get_settings()
    validate_domain_config_environment(reload_modules=True)
    return cfg


def settings_sanitized_summary(current: Settings | None = None) -> dict[str, Any]:
    """Return non-secret runtime settings for startup logs."""
    cfg = current or get_settings()
    return {
        "app": {
            "name": cfg.app_name,
            "env": cfg.app_env,
            "debug": cfg.app_debug,
            "cors_origins_count": len([item for item in cfg.cors_allowed_origins.split(",") if item.strip()]),
            "config_secret_key_configured": bool(cfg.config_secret_key),
            "log_level": cfg.log_level,
            "upload_max_bytes": cfg.upload_max_bytes,
            "upload_transport_limit": cfg.upload_transport_limit,
            "account_trade_amount_tolerance_ratio": cfg.account_trade_amount_tolerance_ratio,
        },
        "db": {
            "postgres_dsn_configured": bool(cfg.postgres_dsn),
            "alembic_database_url_configured": bool(cfg.alembic_database_url),
            "pool_size": cfg.db_pool_size,
            "max_overflow": cfg.db_max_overflow,
            "pool_timeout": cfg.db_pool_timeout,
            "pool_recycle": cfg.db_pool_recycle,
            "thread_pool_tokens": cfg.thread_pool_tokens,
        },
        "redis": {
            "redis_url_configured": bool(cfg.redis_url),
            "dramatiq_broker_url_configured": bool(cfg.dramatiq_broker_url),
        },
        "llm": {
            "base_url_configured": bool(cfg.llm_base_url),
            "api_key_configured": bool(cfg.llm_api_key),
            "model_configured": bool(cfg.llm_model),
            "timeout_seconds": cfg.llm_timeout_seconds,
            "max_retries": cfg.llm_max_retries,
        },
        "tushare": {
            "token_configured": bool(cfg.tushare_token),
            "api_url_configured": bool(cfg.tushare_api_url),
            "rate_per_minute": cfg.tushare_rate_per_minute,
            "min_interval_seconds": cfg.tushare_min_interval_seconds,
            "parallel_workers": cfg.tushare_parallel_workers,
            "verify_token_url_configured": bool(cfg.tushare_verify_token_url),
            "mcp_url_configured": bool(cfg.tushare_mcp_url),
        },
        "object_storage": {
            "backend": cfg.object_storage_backend,
            "bucket_configured": bool(cfg.object_storage_bucket),
            "endpoint_url_configured": bool(cfg.object_storage_endpoint_url),
            "access_key_configured": bool(cfg.object_storage_access_key),
            "secret_key_configured": bool(cfg.object_storage_secret_key),
            "local_root": project_relative_path(cfg.object_storage_local_root),
        },
        "notifications": {
            "default_channels": cfg.notify_default_channels,
            "smtp_configured": bool(cfg.smtp_host and cfg.smtp_username and cfg.smtp_password),
            "pushplus_configured": bool(cfg.pushplus_token),
            "serverchan_configured": bool(cfg.serverchan_send_key),
            "wecom_configured": bool(cfg.wecom_webhook_url),
            "max_retries": cfg.notify_max_retries,
        },
        "external_apis": {
            "clickhouse_configured": bool(cfg.clickhouse_dsn),
        },
        "alerts": {
            "major_negative_severity_threshold": cfg.alert_major_negative_severity_threshold,
            "major_negative_lookback_days": cfg.alert_major_negative_lookback_days,
            "major_negative_level_weights_configured": bool(cfg.alert_major_negative_level_weights),
        },
    }


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings(**_settings_values_from_env())
    except ValidationError as exc:
        raise ValueError(f"Invalid runtime settings: {format_settings_error(exc)}") from exc


settings = get_settings()
