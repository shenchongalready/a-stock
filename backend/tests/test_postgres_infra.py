from contextlib import contextmanager
from pathlib import Path

import pytest

from src.infrastructure import postgres
from src.infrastructure.sql_identifiers import (
    quote_identifier,
    require_column,
    require_columns,
    require_discovered_table,
    require_table,
)


def test_infra_baseline_revision_defines_operational_tables() -> None:
    revision_path = Path("alembic/versions/20260606_001_infra_baseline.py")
    source = revision_path.read_text(encoding="utf-8")

    assert 'revision = "20260606_001"' in source
    assert '"migration_batches"' in source
    assert '"task_runs"' in source
    assert "uq_task_runs_idempotency_key" in source
    assert "timescaledb" in source


def test_task_retry_timeout_revision_extends_task_runs() -> None:
    revision_path = Path("alembic/versions/20260607_002_task_retry_timeout.py")
    source = revision_path.read_text(encoding="utf-8")

    assert 'revision = "20260607_002"' in source
    assert 'down_revision = "20260606_001"' in source
    assert '"max_retries"' in source
    assert '"retry_delay_seconds"' in source
    assert '"timeout_seconds"' in source
    assert "idx_task_runs_deadline_status" in source


def test_db002c_revision_defines_contracts_and_store_templates() -> None:
    revision_path = Path("alembic/versions/20260607_003_migration_contracts_and_store_templates.py")
    source = revision_path.read_text(encoding="utf-8")

    assert 'revision = "20260607_003"' in source
    assert 'down_revision = "20260607_002"' in source
    assert '"migration_table_contracts"' in source
    assert '"migration_reconciliation_checks"' in source
    assert '"app_users"' in source
    assert '"investment_accounts"' in source
    assert '"ts_daily_quotes"' in source
    assert '"ts_event_returns"' in source
    assert "create_hypertable" in source


def test_db002f_backtest_revision_defines_timescale_facts_and_policies() -> None:
    revision_path = Path("alembic/versions/20260608_018_backtest_timescale_policies.py")
    source = revision_path.read_text(encoding="utf-8")

    assert 'revision = "20260608_018"' in source
    assert 'down_revision = "20260608_017"' in source
    assert '"ts_backtest_runs"' in source
    assert '"ts_backtest_equity_points"' in source
    assert '"timescale_policy_registry"' in source
    assert "add_compression_policy" in source
    assert "add_retention_policy" in source
    assert "ts_stock_fund_flow_minute_daily" in source


def test_session_scope_reuses_module_level_session_factory() -> None:
    source = Path("src/infrastructure/postgres.py").read_text(encoding="utf-8")
    session_scope = source[source.index("def session_scope") :]

    assert "_SQLALCHEMY: tuple[Any, Any, Any] | None = None" in source
    assert "_SESSION_FACTORY: Any | None = None" in source
    assert "def get_session_factory()" in source
    assert "session = get_session_factory()()" in session_scope
    assert "sessionmaker(bind=get_engine()" not in session_scope
    assert "_SESSION_FACTORY = None" in source[source.index("def dispose_engine") :]


def test_db_pool_and_thread_pool_are_configurable() -> None:
    settings_source = Path("src/config/settings.py").read_text(encoding="utf-8")
    postgres_source = Path("src/infrastructure/postgres.py").read_text(encoding="utf-8")
    main_source = Path("src/main.py").read_text(encoding="utf-8")
    env_source = Path(".env.example").read_text(encoding="utf-8")

    for key in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT", "DB_POOL_RECYCLE", "THREAD_POOL_TOKENS"):
        assert key in settings_source
        assert f"{key}=" in env_source

    assert "pool_size=settings.db_pool_size" in postgres_source
    assert "max_overflow=settings.db_max_overflow" in postgres_source
    assert "pool_timeout=settings.db_pool_timeout" in postgres_source
    assert "pool_recycle=settings.db_pool_recycle" in postgres_source
    assert "current_default_thread_limiter()" in main_source
    assert "limiter.total_tokens = settings.thread_pool_tokens" in main_source


def test_postgres_query_helpers_normalize_rows_and_empty_results(monkeypatch: pytest.MonkeyPatch) -> None:
    class MappingResult:
        rowcount = 0

        def __init__(self, rows):
            self.rows = rows

        def mappings(self):
            return self

        def one_or_none(self):
            return self.rows[0] if self.rows else None

        def all(self):
            return self.rows

        def scalar_one_or_none(self):
            return self.rows[0]["value"] if self.rows else None

    class ExecuteResult(MappingResult):
        rowcount = 3

    class FakeSession:
        def execute(self, statement, params=None):
            sql = str(statement)
            if "empty" in sql:
                return MappingResult([])
            if "update_table" in sql:
                return ExecuteResult([])
            if "count_table" in sql:
                return MappingResult([{"value": 7}])
            return MappingResult([{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}])

    @contextmanager
    def fake_session_scope():
        yield FakeSession()

    monkeypatch.setattr(postgres, "session_scope", fake_session_scope)

    assert postgres.fetch_one("SELECT * FROM sample") == {"id": 1, "name": "alpha"}
    assert postgres.fetch_one("SELECT * FROM empty") is None
    assert postgres.fetch_all("SELECT * FROM sample") == [{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}]
    assert postgres.fetch_val("SELECT value FROM count_table") == 7
    assert postgres.execute("UPDATE update_table SET name = :name", {"name": "next"}) == 3
    assert postgres.fetch_one_returning("INSERT INTO sample DEFAULT VALUES RETURNING *") == {"id": 1, "name": "alpha"}


def test_postgres_fetch_page_and_pagination_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, int]] = []

    monkeypatch.setattr(postgres, "fetch_val", lambda sql, params=None: 12)

    def fake_fetch_all(sql, params=None):
        calls.append(dict(params or {}))
        return [{"id": 1}]

    monkeypatch.setattr(postgres, "fetch_all", fake_fetch_all)

    page = postgres.fetch_page(
        "SELECT * FROM sample LIMIT :limit OFFSET :offset",
        "SELECT COUNT(*) AS value FROM sample",
        {"kind": "demo"},
        limit=800,
        offset=5,
        max_limit=100,
    )

    assert page == {"rows": [{"id": 1}], "total": 12, "limit": 100, "offset": 5}
    assert calls == [{"kind": "demo", "limit": 100, "offset": 5}]

    with pytest.raises(ValueError):
        postgres.normalize_pagination(limit=0)
    with pytest.raises(ValueError):
        postgres.normalize_pagination(offset=-1)
    with pytest.raises(ValueError):
        postgres.normalize_pagination(max_limit=0)


def test_sql_identifier_whitelist_rejects_unknown_tables_and_columns() -> None:
    assert require_table("ts_daily_quotes") == "ts_daily_quotes"
    assert require_column("ts_daily_quotes", "trade_date") == "trade_date"
    assert require_columns("research_portfolios", ["name", "status"]) == ["name", "status"]
    assert require_discovered_table("runtime_table", {"runtime_table"}) == "runtime_table"
    assert quote_identifier("runtime_table") == '"runtime_table"'

    with pytest.raises(ValueError):
        require_table("ts_daily_quotes; DROP TABLE app_users")
    with pytest.raises(ValueError):
        require_table("app_users")
    with pytest.raises(ValueError):
        require_column("ts_daily_quotes", "password_hash")
    with pytest.raises(ValueError):
        require_discovered_table("other_table", {"runtime_table"})
