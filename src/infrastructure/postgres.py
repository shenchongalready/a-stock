from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from src.config.settings import settings
from src.infrastructure.request_query_cancellation import register_session_for_disconnect
from src.infrastructure.task_execution_context import current_statement_timeout_ms, task_deadline_checkpoint
from src.infrastructure.tenant_context import DB_ROLE_BYPASS, DB_ROLE_OWNER, current_db_role, current_user_id

logger = logging.getLogger(__name__)


_ENGINES: dict[str, Any] = {}
_SESSION_FACTORIES: dict[str, Any] = {}
_SQLALCHEMY: tuple[Any, Any, Any] | None = None

ENGINE_OWNER = "owner"
ENGINE_APP = "app"
ENGINE_JOB = "job"


def _sqlalchemy() -> tuple[Any, Any, Any]:
    global _SQLALCHEMY
    if _SQLALCHEMY is not None:
        return _SQLALCHEMY
    try:
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import sessionmaker
    except ImportError as exc:  # pragma: no cover - exercised only without infra extra
        raise RuntimeError("PostgreSQL support requires installing the infra extra") from exc
    _SQLALCHEMY = (create_engine, text, sessionmaker)
    return _SQLALCHEMY


def get_engine() -> Any:
    key = _engine_key()
    if key not in _ENGINES:
        create_engine, _, _ = _sqlalchemy()
        _ENGINES[key] = create_engine(
            _dsn_for_engine(key),
            pool_pre_ping=True,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout,
            pool_recycle=settings.db_pool_recycle,
            future=True,
        )
    return _ENGINES[key]


def get_session_factory() -> Any:
    key = _engine_key()
    if key not in _SESSION_FACTORIES:
        _, _, sessionmaker = _sqlalchemy()
        _SESSION_FACTORIES[key] = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            expire_on_commit=False,
            future=True,
        )
    return _SESSION_FACTORIES[key]


def dispose_engine() -> None:
    for engine in _ENGINES.values():
        engine.dispose()
    _ENGINES.clear()
    _SESSION_FACTORIES.clear()


def rls_enforcement_enabled() -> bool:
    return bool(settings.rls_enforce and settings.postgres_app_password and settings.postgres_job_password)


def _engine_key() -> str:
    if not rls_enforcement_enabled():
        return ENGINE_OWNER
    role = current_db_role()
    if role == DB_ROLE_BYPASS:
        return ENGINE_JOB
    if role == DB_ROLE_OWNER:
        return ENGINE_OWNER
    return ENGINE_APP


def _dsn_for_engine(engine_key: str) -> str:
    if engine_key == ENGINE_OWNER:
        return settings.postgres_dsn
    try:
        from sqlalchemy.engine import make_url
    except ImportError as exc:  # pragma: no cover - SQLAlchemy import handled by _sqlalchemy
        raise RuntimeError("PostgreSQL support requires installing the infra extra") from exc
    url = make_url(settings.postgres_dsn)
    if engine_key == ENGINE_APP:
        url = url.set(username="a_stock_app", password=settings.postgres_app_password)
    elif engine_key == ENGINE_JOB:
        url = url.set(username="a_stock_job", password=settings.postgres_job_password)
    else:
        raise ValueError(f"unsupported engine key: {engine_key}")
    return url.render_as_string(hide_password=False)


@contextmanager
def session_scope() -> Iterator[Any]:
    session = get_session_factory()()
    disconnect_registration = None
    try:
        # Only route-scoped heavy GET middleware installs a registry. All other
        # sessions keep the previous zero-work path.
        disconnect_registration = register_session_for_disconnect(session)
        statement_timeout_ms = current_statement_timeout_ms()
        if statement_timeout_ms is not None:
            # Task queue policy is installed at transaction start. Repositories may
            # still SET LOCAL a tighter value afterwards; this baseline never runs
            # late enough to widen an existing repository-specific timeout.
            session.execute(
                _text("SELECT set_config('statement_timeout', :statement_timeout_ms, true)"),
                {"statement_timeout_ms": str(int(statement_timeout_ms))},
            )
        user_id = current_user_id()
        if user_id is not None:
            session.execute(_text("SELECT set_config('app.current_user_id', :user_id, true)"), {"user_id": str(user_id)})
        yield session
        # DP-P0-2: the final budget check lives inside the transaction boundary.
        # Raising here enters the rollback path, so a task cannot be marked failed
        # after business rows have already committed.
        task_deadline_checkpoint("db.transaction.before_commit")
        if disconnect_registration is not None:
            disconnect_registration.ensure_connected()
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        if disconnect_registration is not None:
            disconnect_registration.close()
        session.close()


def _text(statement: str) -> Any:
    _, text, _ = _sqlalchemy()
    return text(statement)


def _params(params: dict[str, Any] | None) -> dict[str, Any]:
    return params or {}


@contextmanager
def _observed_query(sql: str) -> Iterator[None]:
    """B-P1-8 ①a/e 中央钩(fetch_*/execute 共同层·不逐调用点插桩):
    - contextvar 累加(请求内 DB 查询数/总耗时·HTTP 中间件/task 外层 begin);
    - 慢 SQL(> OBS_SLOW_SQL_MS·默认 500ms)日志带 route/task 上下文(log 关联·不建新表)。
    覆盖注:session_scope 直用面(repo 层裸 session)不经此钩=不计入(如实标·中央钩按派工
    字面钩 fetch_* helpers)。观测层异常绝不打挂查询。"""
    from src.infrastructure import metrics as _metrics

    started = time.perf_counter()
    try:
        yield
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        try:
            _metrics.record_db_query(elapsed_ms)
            if elapsed_ms >= _metrics.slow_sql_threshold_ms():
                logger.warning(
                    "slow sql elapsed_ms=%.1f context=%s sql=%s",
                    elapsed_ms,
                    _metrics.current_observation_ident() or "-",
                    " ".join(str(sql).split())[:300],
                )
        except Exception:  # noqa: BLE001 - 观测钩绝不影响查询结果
            pass


def fetch_one(sql: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    with _observed_query(sql), session_scope() as session:
        row = session.execute(_text(sql), _params(params)).mappings().one_or_none()
    return dict(row) if row is not None else None


def fetch_all(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    with _observed_query(sql), session_scope() as session:
        rows = session.execute(_text(sql), _params(params)).mappings().all()
    return [dict(row) for row in rows]


def fetch_val(sql: str, params: dict[str, Any] | None = None) -> Any:
    with _observed_query(sql), session_scope() as session:
        return session.execute(_text(sql), _params(params)).scalar_one_or_none()


def execute(sql: str, params: dict[str, Any] | None = None) -> int:
    with _observed_query(sql), session_scope() as session:
        result = session.execute(_text(sql), _params(params))
    return int(result.rowcount or 0)


def fetch_one_returning(sql: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    return fetch_one(sql, params)


def normalize_pagination(limit: int = 100, offset: int = 0, *, max_limit: int = 500) -> tuple[int, int]:
    if limit < 1:
        raise ValueError("limit must be >= 1")
    if offset < 0:
        raise ValueError("offset must be >= 0")
    if max_limit < 1:
        raise ValueError("max_limit must be >= 1")
    return min(limit, max_limit), offset


def fetch_page(
    rows_sql: str,
    count_sql: str,
    params: dict[str, Any] | None = None,
    *,
    limit: int = 100,
    offset: int = 0,
    max_limit: int = 500,
) -> dict[str, Any]:
    safe_limit, safe_offset = normalize_pagination(limit=limit, offset=offset, max_limit=max_limit)
    page_params = {**_params(params), "limit": safe_limit, "offset": safe_offset}
    total = int(fetch_val(count_sql, _params(params)) or 0)
    rows = fetch_all(rows_sql, page_params)
    return {"rows": rows, "total": total, "limit": safe_limit, "offset": safe_offset}


def _safe_error(exc: Exception) -> dict[str, object]:
    return {
        "status": "error",
        "access_mode": "pooled_postgresql",
        "error_type": type(exc).__name__,
        "message": str(exc),
    }


def postgres_health() -> dict[str, object]:
    try:
        _, text, _ = _sqlalchemy()
        with get_engine().connect() as connection:
            row = connection.execute(
                text(
                    """
                    SELECT
                        current_database() AS database_name,
                        current_user AS user_name,
                        current_setting('server_version') AS server_version
                    """
                )
            ).mappings().one()
            extensions = connection.execute(
                text("SELECT extname FROM pg_extension ORDER BY extname")
            ).scalars().all()
            alembic_table = connection.execute(
                text("SELECT to_regclass('public.alembic_version')")
            ).scalar_one()
            alembic_current = None
            if alembic_table:
                alembic_current = connection.execute(
                    text("SELECT version_num FROM alembic_version ORDER BY version_num LIMIT 1")
                ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001
        return _safe_error(exc)

    return {
        "status": "ok",
        "access_mode": "pooled_postgresql",
        "database": row["database_name"],
        "user": row["user_name"],
        "server_version": row["server_version"],
        "extensions": extensions,
        "alembic_current": alembic_current,
    }
