from __future__ import annotations

import importlib.util
import inspect
import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.api import auth_dependencies, market_routes
from src.api.auth_dependencies import current_user
from src.api.response_models import (
    DataSourceHealthHistory,
    DataSourceHealthHistoryRow,
)
from src.config import lifecycle_observability_config as lifecycle_config
from src.schedulers import jobs
from src.services.data_sync import data_source_health_service as source_health
from src.services.data_sync import data_sync_unit_service as sync_units
from src.services.ops import ops_monitoring_service
from src.services.ops import provider_health_snapshot_service as provider_health
from src.services.ops.auth_service import CurrentUser


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "alembic/versions/20260723_114_lifecycle_observability.py"
ADMIN = CurrentUser(1, "admin", None, None, "ADMIN", "ACTIVE")
ORDINARY_USER = CurrentUser(2, "user", None, None, "USER", "ACTIVE")


class _Result:
    def __init__(
        self,
        *,
        scalar: Any = None,
        rows: list[dict[str, Any]] | None = None,
    ) -> None:
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self) -> Any:
        return self._scalar

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Session:
    def __init__(
        self,
        results: list[_Result] | None = None,
        *,
        fail_at: int | None = None,
    ) -> None:
        self.results = list(results or [])
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail_at = fail_at

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        self.calls.append((str(statement), dict(params or {})))
        if self.fail_at is not None and len(self.calls) == self.fail_at:
            raise RuntimeError("history write failed")
        return self.results.pop(0) if self.results else _Result()


class _MigrationContext:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    @contextmanager
    def autocommit_block(self):
        self.events.append("autocommit:begin")
        try:
            yield
        finally:
            self.events.append("autocommit:end")


class _MigrationOp:
    def __init__(
        self,
        *,
        fail_create_concurrently_once: bool = False,
        fail_drop_concurrently_once: bool = False,
        fail_create_table_once: bool = False,
    ) -> None:
        self.events: list[str] = []
        self.context = _MigrationContext(self.events)
        self.fail_create_concurrently_once = fail_create_concurrently_once
        self.fail_drop_concurrently_once = fail_drop_concurrently_once
        self.fail_create_table_once = fail_create_table_once
        self.index_state: str | None = None

    def get_context(self) -> _MigrationContext:
        return self.context

    def execute(self, statement: Any) -> None:
        sql = str(statement).strip()
        self.events.append(f"execute:{sql}")
        if "DROP INDEX CONCURRENTLY" in sql:
            if self.fail_drop_concurrently_once:
                self.fail_drop_concurrently_once = False
                raise RuntimeError("concurrent drop failed")
            self.index_state = None
            return
        if "CREATE INDEX CONCURRENTLY" in sql:
            if self.index_state is not None:
                raise RuntimeError("duplicate relation")
            if self.fail_create_concurrently_once:
                self.fail_create_concurrently_once = False
                self.index_state = "invalid"
                raise RuntimeError("concurrent create failed")
            self.index_state = "valid"

    def create_table(self, name: str, *_args: Any, **_kwargs: Any) -> None:
        self.events.append(f"create_table:{name}")
        if self.fail_create_table_once:
            self.fail_create_table_once = False
            raise RuntimeError("transactional table create failed")

    def create_index(
        self,
        name: str,
        table_name: str,
        *_args: Any,
        **_kwargs: Any,
    ) -> None:
        self.events.append(f"create_index:{name}:{table_name}")


def _load_migration() -> Any:
    spec = importlib.util.spec_from_file_location("migration_114", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _health_http_app(user: CurrentUser | None) -> FastAPI:
    app = FastAPI()
    app.include_router(market_routes.router)
    if user is not None:
        app.dependency_overrides[current_user] = lambda: user
    return app


def test_migration_114_hypertable_policies_index_and_lossy_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load_migration()
    source = MIGRATION.read_text(encoding="utf-8")
    schema = (ROOT / "src/infrastructure/schema.py").read_text(encoding="utf-8")
    script = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))

    assert migration.revision == "20260723_114"
    assert migration.down_revision == "20260722_113"
    assert script.get_heads() == ["20260725_115"]
    assert "create_hypertable" in source
    assert "provider_health_history" in source
    assert "timescaledb.compress_segmentby = 'source_kind,source_key'" in source
    assert "add_compression_policy" in source and "INTERVAL '7 days'" in source
    assert "add_retention_policy" in source and "INTERVAL '90 days'" in source
    assert "CREATE INDEX CONCURRENTLY" in source
    assert "idx_data_sync_units_terminal_retention" in source
    assert "WHERE status IN ('OK', 'SKIPPED', 'FAILED')" in source
    assert "ANALYZE provider_health_history" in source
    assert "ANALYZE data_sync_units" in source
    upgrade_source, downgrade_source = source.split("def downgrade() -> None:", 1)
    drop_invalid_at = upgrade_source.index(
        "DROP INDEX CONCURRENTLY IF EXISTS "
    )
    create_index_at = upgrade_source.index(
        "CREATE INDEX CONCURRENTLY idx_data_sync_units_terminal_retention"
    )
    create_table_at = upgrade_source.index(
        'op.create_table(\n        "provider_health_history"'
    )
    assert drop_invalid_at < create_index_at < create_table_at
    assert "CREATE INDEX CONCURRENTLY IF NOT EXISTS" not in upgrade_source
    assert downgrade_source.index(
        "DROP TABLE IF EXISTS provider_health_history"
    ) < downgrade_source.index(
        "DROP INDEX CONCURRENTLY IF EXISTS"
    )
    assert "provider_health_history" in schema
    assert "idx_provider_health_history_source_time" in schema
    assert "provider_health_history" in inspect.getsource(
        __import__("src.infrastructure.schema", fromlist=["CORE_TABLES"])
    )

    monkeypatch.delenv("ALLOW_LOSSY_DOWNGRADE_114", raising=False)
    with pytest.raises(RuntimeError, match="ALLOW_LOSSY_DOWNGRADE_114=1"):
        migration.downgrade()


def test_migration_114_concurrent_failure_is_replayable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load_migration()
    fake_op = _MigrationOp(fail_create_concurrently_once=True)
    monkeypatch.setattr(migration, "op", fake_op)

    with pytest.raises(RuntimeError, match="concurrent create failed"):
        migration.upgrade()
    assert fake_op.index_state == "invalid"
    assert not any(event.startswith("create_table:") for event in fake_op.events)

    fake_op.events.clear()
    migration.upgrade()
    assert fake_op.index_state == "valid"
    drop_invalid_at = next(
        index
        for index, event in enumerate(fake_op.events)
        if "DROP INDEX CONCURRENTLY IF EXISTS" in event
    )
    create_index_at = next(
        index
        for index, event in enumerate(fake_op.events)
        if "CREATE INDEX CONCURRENTLY idx_data_sync_units_terminal_retention"
        in event
    )
    create_table_at = fake_op.events.index(
        "create_table:provider_health_history"
    )
    assert drop_invalid_at < create_index_at < create_table_at


def test_migration_114_replays_after_transactional_phase_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load_migration()
    fake_op = _MigrationOp(fail_create_table_once=True)
    monkeypatch.setattr(migration, "op", fake_op)

    with pytest.raises(RuntimeError, match="transactional table create failed"):
        migration.upgrade()
    assert fake_op.index_state == "valid"

    fake_op.events.clear()
    migration.upgrade()
    assert fake_op.index_state == "valid"
    drop_invalid_at = next(
        index
        for index, event in enumerate(fake_op.events)
        if "DROP INDEX CONCURRENTLY IF EXISTS" in event
    )
    create_index_at = next(
        index
        for index, event in enumerate(fake_op.events)
        if "CREATE INDEX CONCURRENTLY idx_data_sync_units_terminal_retention"
        in event
    )
    create_table_at = fake_op.events.index(
        "create_table:provider_health_history"
    )
    assert drop_invalid_at < create_index_at < create_table_at


def test_migration_114_downgrade_replays_after_concurrent_drop_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = _load_migration()
    fake_op = _MigrationOp(fail_drop_concurrently_once=True)
    monkeypatch.setattr(migration, "op", fake_op)
    monkeypatch.setenv("ALLOW_LOSSY_DOWNGRADE_114", "1")

    with pytest.raises(RuntimeError, match="concurrent drop failed"):
        migration.downgrade()
    table_drop_at = next(
        index
        for index, event in enumerate(fake_op.events)
        if "DROP TABLE IF EXISTS provider_health_history" in event
    )
    concurrent_drop_at = next(
        index
        for index, event in enumerate(fake_op.events)
        if "DROP INDEX CONCURRENTLY IF EXISTS" in event
    )
    assert table_drop_at < concurrent_drop_at

    fake_op.events.clear()
    migration.downgrade()
    assert any(
        "DROP TABLE IF EXISTS provider_health_history" in event
        for event in fake_op.events
    )
    assert any(
        "DROP INDEX CONCURRENTLY IF EXISTS" in event
        for event in fake_op.events
    )


def test_health_latest_and_history_are_one_transaction_and_details_are_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session([_Result(scalar=None)])
    commits = 0
    rollbacks = 0

    @contextmanager
    def fake_scope():
        nonlocal commits, rollbacks
        try:
            yield session
        except Exception:
            rollbacks += 1
            raise
        else:
            commits += 1

    monkeypatch.setattr(source_health, "session_scope", fake_scope)
    source_health._upsert(
        {
            "source_key": "provider",
            "label": "Provider",
            "category": "news",
            "endpoint": "postgresql://secret@host/db",
            "status": "OK",
            "latency_ms": 0,
            "http_status": 200,
            "sample_size": 0,
            "error_message": "Traceback /Users/shen/private.py SQL token=secret",
            "checked_at": datetime(2026, 7, 23, tzinfo=timezone.utc),
        },
        status_ok=True,
    )

    assert commits == 1 and rollbacks == 0
    assert len(session.calls) == 3
    assert "SELECT last_success_at" in session.calls[0][0]
    assert "INSERT INTO data_source_health" in session.calls[1][0]
    assert "INSERT INTO provider_health_history" in session.calls[2][0]
    details = session.calls[2][1]["details"]
    assert "Traceback" not in details
    assert "/Users/" not in details
    assert "postgresql://" not in details
    assert "secret" not in details
    assert json.loads(details)["http_status"] == 200


def test_history_failure_rolls_back_latest_in_same_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session([_Result(scalar=None)], fail_at=3)
    commits = 0
    rollbacks = 0

    @contextmanager
    def fake_scope():
        nonlocal commits, rollbacks
        try:
            yield session
        except Exception:
            rollbacks += 1
            raise
        else:
            commits += 1

    monkeypatch.setattr(source_health, "session_scope", fake_scope)
    with pytest.raises(RuntimeError, match="history write failed"):
        source_health._upsert(
            {
                "source_key": "provider",
                "label": "Provider",
                "category": "news",
                "status": "FAIL",
                "checked_at": datetime(2026, 7, 23, tzinfo=timezone.utc),
            },
            status_ok=False,
        )
    assert commits == 0 and rollbacks == 1


def test_runtime_provider_snapshot_and_history_are_atomic_and_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session()

    @contextmanager
    def fake_scope():
        yield session

    monkeypatch.setattr(provider_health, "_snapshot_table_exists", lambda: True)
    monkeypatch.setattr(provider_health, "session_scope", fake_scope)
    provider_health._save_snapshot(
        {
            "generated_at": "2026-07-23T00:00:00+00:00",
            "window_minutes": 1440,
            "provider_count": 1,
            "status_counts": {"degraded": 1},
            "providers": [
                {
                    "provider": "tushare",
                    "dataset": "api_calls",
                    "health": "degraded",
                    "health_rank": 1,
                    "latency_ms": 0,
                    "recent_units": 0,
                    "last_error": "Traceback /tmp/private.py token=secret",
                }
            ],
        }
    )

    assert len(session.calls) == 2
    assert "provider_health_snapshots" in session.calls[0][0]
    assert "provider_health_history" in session.calls[1][0]
    history = session.calls[1][1]["history_rows"]
    assert "Traceback" not in history
    assert "/tmp/" not in history
    assert "secret" not in history
    assert json.loads(history)[0]["latency_ms"] == 0


def test_latest_only_bytes_shape_and_explicit_bounded_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    latest_session = _Session(
        [
            _Result(
                rows=[
                    {
                        "source_key": "a",
                        "label": "A",
                        "category": "news",
                        "status": "OK",
                        "checked_at": datetime(2026, 7, 23, 1, 2, 3),
                        "last_success_at": datetime(2026, 7, 23, 1, 2, 3),
                    }
                ]
            )
        ]
    )

    @contextmanager
    def latest_scope():
        yield latest_session

    monkeypatch.setattr(source_health, "session_scope", latest_scope)
    baseline = source_health.list_health()
    assert baseline == {
        "results": [
            {
                "source_key": "a",
                "label": "A",
                "category": "news",
                "status": "OK",
                "checked_at": "2026-07-23T01:02:03",
                "last_success_at": "2026-07-23T01:02:03",
            }
        ],
        "summary": {
            "total": 1,
            "ok": 1,
            "slow": 0,
            "fail": 0,
            "planned": 0,
            "disabled": 0,
            "retired_excluded": 0,
        },
        "last_checked_at": "2026-07-23T01:02:03",
    }
    assert len(latest_session.calls) == 1

    history_session = _Session(
        [
            _Result(
                rows=[
                    {
                        "source_kind": "data_source",
                        "source_key": "a",
                        "dataset": "news",
                        "sample_count": 3,
                        "success_rate": 0,
                        "p95_latency_ms": 0,
                        "consecutive_failures": 3,
                        "last_observed_at": datetime(
                            2026, 7, 23, tzinfo=timezone.utc
                        ),
                    }
                ]
            )
        ]
    )

    @contextmanager
    def history_scope():
        yield history_session

    monkeypatch.setattr(source_health, "session_scope", history_scope)
    history = source_health.summarize_health_history(days=7)
    assert history["days"] == 7
    assert history["sources"][0]["success_rate"] == 0.0
    assert history["sources"][0]["p95_latency_ms"] == 0.0
    sql, params = history_session.calls[0]
    assert "observed_at >=" in sql
    assert "observed_at <= now()" in sql
    assert sql.index("observed_at <= now()") < sql.index("GROUP BY")
    assert "INTERVAL '1 day'" in sql
    assert params["history_days"] == 7
    assert set(params["success_statuses"]) == {"ok", "slow", "ready"}
    with pytest.raises(ValueError, match="7 or 30"):
        source_health.summarize_health_history(days=1)


def test_health_history_openapi_is_closed_and_rejects_extra_fields() -> None:
    api = FastAPI()
    api.include_router(market_routes.router)
    schemas = api.openapi()["components"]["schemas"]
    history_schema = schemas["DataSourceHealthHistory"]
    row_schema = schemas["DataSourceHealthHistoryRow"]

    assert history_schema["additionalProperties"] is False
    assert set(history_schema["properties"]) == {
        "days",
        "query_version",
        "sources",
    }
    assert row_schema["additionalProperties"] is False
    assert set(row_schema["properties"]) == {
        "source_kind",
        "source_key",
        "dataset",
        "sample_count",
        "success_rate",
        "p95_latency_ms",
        "consecutive_failures",
        "last_observed_at",
    }

    with pytest.raises(ValidationError, match="extra_forbidden"):
        DataSourceHealthHistory.model_validate(
            {
                "days": 7,
                "query_version": "v1",
                "sources": [],
                "unexpected": "forbidden",
            }
        )
    with pytest.raises(ValidationError, match="extra_forbidden"):
        DataSourceHealthHistoryRow.model_validate(
            {
                "source_kind": "provider",
                "source_key": "tushare",
                "sample_count": 1,
                "consecutive_failures": 0,
                "unexpected": "forbidden",
            }
        )


def test_health_route_defaults_to_latest_and_only_explicit_history_adds_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[int] = []
    monkeypatch.setattr(
        market_routes,
        "list_data_source_health",
        lambda *, history_days=0: seen.append(history_days)
        or {"results": [], "summary": {}, "last_checked_at": None},
    )
    market_routes.list_data_source_health_api(
        history_days=0,
        _={"id": 1},  # type: ignore[arg-type]
    )
    market_routes.list_data_source_health_api(
        history_days=30,
        _={"id": 1},  # type: ignore[arg-type]
    )
    assert seen == [0, 30]


def test_health_history_query_real_http_matrix_and_admin_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[int] = []

    def fake_health(*, history_days: int = 0) -> dict[str, Any]:
        assert type(history_days) is int
        seen.append(history_days)
        result: dict[str, Any] = {
            "results": [{"source_key": "provider", "sample_size": 0}],
            "summary": {"total": 1, "ok": 1},
            "last_checked_at": None,
        }
        if history_days:
            result["history"] = {
                "days": history_days,
                "query_version": "provider_health_history_v1",
                "sources": [],
            }
        return result

    monkeypatch.setattr(market_routes, "list_data_source_health", fake_health)
    client = TestClient(_health_http_app(ADMIN))

    default_response = client.get("/admin/data-sources/health")
    zero_response = client.get("/admin/data-sources/health?history_days=0")
    seven_response = client.get("/admin/data-sources/health?history_days=7")
    thirty_response = client.get("/admin/data-sources/health?history_days=30")

    assert default_response.status_code == zero_response.status_code == 200
    assert default_response.content == zero_response.content
    assert "history" not in default_response.json()["data"]
    assert seven_response.status_code == thirty_response.status_code == 200
    assert seven_response.json()["data"]["history"]["days"] == 7
    assert thirty_response.json()["data"]["history"]["days"] == 30
    assert seen == [0, 0, 7, 30]

    for invalid in ("1", "-1", "", "abc"):
        response = client.get(
            f"/admin/data-sources/health?history_days={invalid}"
        )
        assert response.status_code == 422
    assert seen == [0, 0, 7, 30]

    monkeypatch.setattr(
        auth_dependencies,
        "get_user_by_api_token",
        lambda _token: None,
    )
    monkeypatch.setattr(
        auth_dependencies,
        "get_user_by_session_token",
        lambda _token: None,
    )
    assert TestClient(_health_http_app(None)).get(
        "/admin/data-sources/health"
    ).status_code == 401
    assert TestClient(_health_http_app(ORDINARY_USER)).get(
        "/admin/data-sources/health"
    ).status_code == 403
    assert seen == [0, 0, 7, 30]


@pytest.mark.parametrize(
    ("query", "expected_history_sql"),
    [
        ("", 0),
        ("?history_days=0", 0),
        ("?history_days=7", 1),
        ("?history_days=30", 1),
    ],
)
def test_health_history_http_query_uses_expected_sql_count(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    expected_history_sql: int,
) -> None:
    sessions: list[_Session] = []

    @contextmanager
    def fake_scope():
        session = _Session([_Result(rows=[])])
        sessions.append(session)
        yield session

    monkeypatch.setattr(source_health, "session_scope", fake_scope)
    response = TestClient(_health_http_app(ADMIN)).get(
        f"/admin/data-sources/health{query}"
    )

    assert response.status_code == 200
    statements = [sql for session in sessions for sql, _params in session.calls]
    history_statements = [
        sql for sql in statements if "FROM provider_health_history" in sql
    ]
    assert len(history_statements) == expected_history_sql
    assert len(statements) == 1 + expected_history_sql
    if expected_history_sql:
        assert response.json()["data"]["history"]["days"] in (7, 30)
    else:
        assert "history" not in response.json()["data"]


def test_health_history_query_openapi_is_integer_enum() -> None:
    schema = _health_http_app(ADMIN).openapi()
    parameter = next(
        item
        for item in schema["paths"]["/admin/data-sources/health"]["get"][
            "parameters"
        ]
        if item["name"] == "history_days"
    )
    reference = parameter["schema"]["$ref"]
    enum_schema = schema["components"]["schemas"][reference.rsplit("/", 1)[-1]]

    assert enum_schema["type"] == "integer"
    assert enum_schema["enum"] == [0, 7, 30]
    assert parameter["schema"]["default"] == 0


def test_terminal_cleanup_is_bounded_locked_and_active_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_session = _Session(
        [
            _Result(),
            _Result(
                rows=[
                    {"status": "OK", "deleted": 9_999},
                    {"status": "FAILED", "deleted": 1},
                ]
            )
        ]
    )
    second_session = _Session([_Result(), _Result(rows=[])])
    sessions = [first_session, second_session]

    @contextmanager
    def fake_scope():
        yield sessions.pop(0)

    monkeypatch.setattr(sync_units, "session_scope", fake_scope)
    result = sync_units.cleanup_terminal_sync_units(
        now=datetime(2026, 7, 23, tzinfo=timezone.utc),
        batch_size=99_999,
        max_batches=99,
        max_wall_seconds=99,
    )

    assert result["batch_size"] == 10_000
    assert result["max_batches"] == 10
    assert result["batches"] == 2
    assert result["deleted"] == 10_000
    assert result["statuses"]["OK"]["deleted"] == 9_999
    assert result["statuses"]["FAILED"]["deleted"] == 1
    first_sql = next(
        sql
        for sql, _params in first_session.calls
        if "DELETE FROM data_sync_units" in sql
    )
    source = inspect.getsource(sync_units.cleanup_terminal_sync_units)
    assert "ORDER BY u.updated_at, u.id" in first_sql
    assert "LIMIT :batch_size" in first_sql
    assert "FOR UPDATE OF u SKIP LOCKED" in first_sql
    assert "task.status IN ('queued', 'running')" in first_sql
    assert "u.status IN ('OK', 'SKIPPED')" in first_sql
    assert "u.status = 'FAILED'" in first_sql
    assert "set_config" in first_session.calls[0][0]
    assert first_session.calls[0][1]["timeout_ms"] <= 99_000
    assert "ORDER BY u.updated_at, u.id" in source
    assert "PENDING" not in source and "RUNNING" not in source


def test_retention_config_safety_bounds_and_scheduler_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert lifecycle_config.DATA_SYNC_UNIT_SUCCESS_RETENTION_DAYS >= 30
    assert lifecycle_config.DATA_SYNC_UNIT_FAILED_RETENTION_DAYS >= 180
    assert lifecycle_config.DATA_SYNC_UNIT_RETENTION_BATCH_SIZE <= 10_000
    assert lifecycle_config.DATA_SYNC_UNIT_RETENTION_MAX_BATCHES <= 10

    monkeypatch.setattr(
        jobs,
        "cleanup_terminal_sync_units",
        lambda **kwargs: {"deleted": 3, "args": kwargs},
    )
    monkeypatch.setattr(
        jobs,
        "timescale_policy_health",
        lambda: {"available": True, "policies": []},
    )
    result = jobs.job_lifecycle_retention(
        {"batch_size": 10_000, "max_batches": 10, "max_wall_seconds": 30}
    )
    assert result["sync_units"]["deleted"] == 3
    assert result["timescale_policies"]["available"] is True

    registered: list[Any] = []
    monkeypatch.setattr(jobs, "register_job", registered.append)
    names = jobs.register_default_jobs()
    target = next(job for job in registered if job.name == "lifecycle_retention")
    assert len(registered) == len(names) == 52
    assert target.cron_hour == 4 and target.cron_minute == 40
    assert target.cron_weekdays == (0, 1, 2, 3, 4, 5, 6)
    assert target.skip_holidays is False
    assert target.args == {
        "batch_size": 10_000,
        "max_batches": 10,
        "max_wall_seconds": 30,
    }


def test_timescale_policy_observation_is_read_only_and_missing_catalog_degrades(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sqls: list[str] = []
    now = datetime.now(timezone.utc)

    def fake_rows(sql: str, _params=None):
        sqls.append(sql)
        return [
            {
                "job_id": 7,
                "proc_name": "policy_compression",
                "hypertable_schema": "public",
                "hypertable_name": "provider_health_history",
                "schedule_interval": "01:00:00",
                "next_start": datetime(2026, 7, 23, tzinfo=timezone.utc),
                "last_run_status": "Failed",
                "last_successful_finish": None,
                "total_runs": 4,
                "total_successes": 1,
                "total_failures": 3,
                "job_status": "Scheduled",
            },
            {
                "job_id": 8,
                "proc_name": "policy_retention",
                "hypertable_schema": "public",
                "hypertable_name": "recent_success",
                "schedule_interval": "01:00:00",
                "next_start": now,
                "last_run_status": "Success",
                "last_successful_finish": now - timedelta(minutes=5),
                "total_runs": 1,
                "total_successes": 1,
                "total_failures": 0,
                "job_status": "Scheduled",
            },
            {
                "job_id": 9,
                "proc_name": "policy_compression",
                "hypertable_schema": "public",
                "hypertable_name": "many_old_failures",
                "schedule_interval": "01:00:00",
                "next_start": now,
                "last_run_status": "Failed",
                "last_successful_finish": now - timedelta(hours=1),
                "total_runs": 101,
                "total_successes": 2,
                "total_failures": 99,
                "job_status": "Scheduled",
            },
            {
                "job_id": 10,
                "proc_name": "policy_retention",
                "hypertable_schema": "public",
                "hypertable_name": "stale_success",
                "schedule_interval": "01:00:00",
                "next_start": now,
                "last_run_status": "Success",
                "last_successful_finish": now - timedelta(hours=24, seconds=1),
                "total_runs": 1,
                "total_successes": 1,
                "total_failures": 0,
                "job_status": "Scheduled",
            },
        ]

    monkeypatch.setattr(ops_monitoring_service, "_rows", fake_rows)
    observed = ops_monitoring_service.timescale_policy_health()
    assert observed["available"] is True
    assert observed["failed_count"] == 2
    assert observed["long_term_failure_count"] == 2
    by_job = {policy["job_id"]: policy for policy in observed["policies"]}
    assert by_job[7]["long_term_failure"] is True
    assert by_job[8]["long_term_failure"] is False
    assert by_job[9]["long_term_failure"] is False
    assert by_job[10]["long_term_failure"] is True
    assert len(sqls) == 1
    assert "timescaledb_information.jobs" in sqls[0]
    assert "timescaledb_information.job_stats" in sqls[0]
    assert not any(
        keyword in sqls[0].upper()
        for keyword in ("UPDATE ", "INSERT ", "DELETE ", "ALTER ")
    )

    monkeypatch.setattr(
        ops_monitoring_service,
        "_rows",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("catalog missing")
        ),
    )
    degraded = ops_monitoring_service.timescale_policy_health()
    assert degraded == {
        "available": False,
        "degraded": True,
        "policies": [],
        "failed_count": 0,
        "long_term_failure_count": 0,
    }


def test_timescale_policy_long_term_boundary_is_exactly_24_hours() -> None:
    now = datetime(2026, 7, 23, 12, tzinfo=timezone.utc)
    predicate = ops_monitoring_service._timescale_policy_has_no_recent_success

    assert predicate(None, now=now) is True
    assert predicate(now - timedelta(minutes=1), now=now) is False
    assert predicate(now - timedelta(hours=24), now=now) is False
    assert predicate(now - timedelta(hours=24, microseconds=1), now=now) is True
