from __future__ import annotations

import contextlib
import inspect
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from src.repositories import data_coverage_locking as locks
from src.repositories import data_coverage_summary_repository as coverage_repo
from src.repositories import timescale_historical_quote_write_mixin as quote_writes
from src.infrastructure.task_execution_context import (
    TaskDeadlineExceeded,
    current_statement_timeout_ms,
    task_checkpoint,
    task_deadline_checkpoint,
    task_deadline_context,
    task_statement_timeout,
)
from src.services.data_sync import data_coverage_summary_service as coverage_service
from src.services.task_handler_parts import snapshots


pytestmark = pytest.mark.unit


class _Result:
    def __init__(self, rows: list[dict[str, Any]] | None = None, *, rowcount: int = 0) -> None:
        self.rows = list(rows or [])
        self.rowcount = rowcount

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self.rows)

    def one(self) -> dict[str, Any]:
        assert len(self.rows) == 1
        return dict(self.rows[0])

    def one_or_none(self) -> dict[str, Any] | None:
        assert len(self.rows) <= 1
        return dict(self.rows[0]) if self.rows else None


class _CoverageSession:
    def __init__(
        self,
        *,
        existing: list[dict[str, Any]] | None = None,
        deleted_codes: list[str] | None = None,
        state: str = "READY",
        fail_on: str | None = None,
    ) -> None:
        self.existing = list(existing or [])
        self.deleted_codes = list(deleted_codes or [])
        self.state = state
        self.fail_on = fail_on
        self.calls: list[tuple[str, Any]] = []

    def execute(self, statement: Any, params: Any = None) -> _Result:
        sql = " ".join(str(statement).split())
        self.calls.append((sql, params))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError(f"injected failure: {self.fail_on}")
        if sql.startswith("SELECT ts_code, trade_date FROM ts_"):
            return _Result(self.existing)
        if "SELECT status FROM data_coverage_summary_state" in sql:
            return _Result([{"status": self.state}])
        if sql.startswith("DELETE FROM ts_") and "RETURNING ts_code" in sql:
            return _Result([{"ts_code": code} for code in self.deleted_codes])
        if sql.startswith("INSERT INTO data_coverage_summary ("):
            return _Result(rowcount=11)
        return _Result()


class _Store(quote_writes.TimescaleHistoricalQuoteWriteMixin):
    pass


def _scope(session: _CoverageSession, outcome: dict[str, bool] | None = None):
    @contextlib.contextmanager
    def cm():
        try:
            yield session
        except Exception:
            if outcome is not None:
                outcome["rolled_back"] = True
            raise
        else:
            if outcome is not None:
                outcome["committed"] = True

    return cm


def _ownership(value: bool):
    @contextlib.contextmanager
    def owner(_table_name: str):
        yield value

    return owner


def _quote(code: str, day: date, close: float = 10.0) -> dict[str, Any]:
    return {
        "ts_code": code,
        "trade_date": day,
        "open": close,
        "high": close,
        "low": close,
        "close": close,
        "pre_close": close,
    }


def _basic(code: str, day: date, close: float = 10.0) -> dict[str, Any]:
    return {"ts_code": code, "trade_date": day, "close": close}


def _adj(code: str, day: date, value: float = 1.0) -> dict[str, Any]:
    return {"ts_code": code, "trade_date": day, "adj_factor": value}


@pytest.mark.parametrize(
    ("method_name", "table_name", "row_factory"),
    [
        ("upsert_daily_quotes", "ts_daily_quotes", _quote),
        ("upsert_daily_basic", "ts_daily_basic", _basic),
        ("upsert_adj_factors", "ts_adj_factors", _adj),
    ],
)
def test_three_table_upserts_count_only_new_unique_keys(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
    table_name: str,
    row_factory: Any,
) -> None:
    day = date(2026, 7, 18)
    existing = [{"ts_code": "000002.SZ", "trade_date": day}]
    session = _CoverageSession(existing=existing)
    monkeypatch.setattr(quote_writes, "session_scope", _scope(session))
    rows = [
        row_factory("000001.SZ", day, 1.0),
        row_factory("000001.sz", day, 2.0),  # duplicate key: last source value, one coverage row
        row_factory("000002.SZ", day, 3.0),  # update: no coverage increment
    ]

    assert getattr(_Store(), method_name)(rows) == 3

    monthly = [
        params
        for sql, params in session.calls
        if sql.startswith("INSERT INTO data_coverage_monthly_summary") and "VALUES" in sql
    ]
    assert len(monthly) == 1
    assert monthly[0] == [
        {
            "table": table_name,
            "bucket_month": date(2026, 7, 1),
            "ts_code": "000001.SZ",
            "earliest": day,
            "latest": day,
            "row_count": 1,
        }
    ]
    final = next(params for sql, params in session.calls if sql.startswith("INSERT INTO data_coverage_summary ("))
    assert final == {"table": table_name, "ts_codes": ["000001.SZ", "000002.SZ"]}


def test_multimonth_locks_are_sorted_and_stable(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _CoverageSession(state="PENDING")
    monkeypatch.setattr(quote_writes, "session_scope", _scope(session))
    rows = [
        _adj("000001.SZ", date(2026, 3, 2)),
        _adj("000001.SZ", date(2026, 1, 2)),
        _adj("000001.SZ", date(2026, 2, 2)),
    ]

    _Store().upsert_adj_factors(rows)

    shared_index = next(i for i, (sql, _) in enumerate(session.calls) if "pg_advisory_xact_lock_shared" in sql)
    month_calls = [
        (i, params)
        for i, (sql, params) in enumerate(session.calls)
        if "pg_advisory_xact_lock(" in sql and params["namespace"] == locks.COVERAGE_MONTH_LOCK_NAMESPACE
    ]
    assert all(shared_index < index for index, _ in month_calls)
    assert [params["lock_id"] for _, params in month_calls] == [
        locks.month_lock_key("ts_adj_factors", date(2026, month, 1))
        for month in (1, 2, 3)
    ]
    assert "hash(" not in inspect.getsource(locks)


@pytest.mark.parametrize("acquired", [False, True])
def test_bootstrap_ownership_uses_stable_session_lock(
    monkeypatch: pytest.MonkeyPatch,
    acquired: bool,
) -> None:
    class ScalarResult:
        def __init__(self, value: bool) -> None:
            self.value = value

        def scalar_one(self) -> bool:
            return self.value

    class Connection:
        def __init__(self) -> None:
            self.calls: list[tuple[str, Any]] = []
            self.commits = 0
            self.closed = False
            self.invalidated = False

        def execute(self, statement: Any, params: Any = None) -> ScalarResult:
            sql = " ".join(str(statement).split())
            self.calls.append((sql, params))
            return ScalarResult(acquired if "pg_try_advisory_lock" in sql else True)

        def commit(self) -> None:
            self.commits += 1

        def invalidate(self) -> None:
            self.invalidated = True

        def close(self) -> None:
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(locks, "get_engine", lambda: type("Engine", (), {"connect": lambda _self: connection})())

    with locks.bootstrap_ownership("ts_daily_quotes") as owns_bootstrap:
        assert owns_bootstrap is acquired

    try_call = next((sql, params) for sql, params in connection.calls if "pg_try_advisory_lock" in sql)
    assert try_call[1] == {
        "namespace": locks.COVERAGE_BOOTSTRAP_LOCK_NAMESPACE,
        "lock_id": locks.COVERAGE_TABLE_LOCK_IDS["ts_daily_quotes"],
    }
    unlock_calls = [(sql, params) for sql, params in connection.calls if "pg_advisory_unlock" in sql]
    assert bool(unlock_calls) is acquired
    assert connection.closed is True and connection.invalidated is False


@pytest.mark.parametrize(
    ("method_name", "table_name", "rows"),
    [
        (
            "replace_daily_quotes_for_date",
            "ts_daily_quotes",
            [_quote("000001.SZ", date(2026, 7, 18)), _quote("000002.SZ", date(2026, 7, 18))],
        ),
        (
            "replace_daily_basic_for_date",
            "ts_daily_basic",
            [_basic("000001.SZ", date(2026, 7, 18)), _basic("000002.SZ", date(2026, 7, 18))],
        ),
    ],
)
def test_replace_same_code_set_does_not_change_month_counts(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
    table_name: str,
    rows: list[dict[str, Any]],
) -> None:
    day = date(2026, 7, 18)
    session = _CoverageSession(deleted_codes=["000001.SZ", "000002.SZ"])
    monkeypatch.setattr(quote_writes, "session_scope", _scope(session))

    getattr(_Store(), method_name)(trade_date=day, rows=rows, minimum_rows=2)

    assert any(sql.startswith(f"DELETE FROM {table_name}") and "RETURNING ts_code" in sql for sql, _ in session.calls)
    assert not any(
        sql.startswith("INSERT INTO data_coverage_monthly_summary") and "VALUES" in sql
        for sql, _ in session.calls
    )
    assert not any(f"FROM {table_name}" in sql and "GROUP BY ts_code" in sql for sql, _ in session.calls)


@pytest.mark.parametrize(
    ("method_name", "table_name", "rows"),
    [
        (
            "replace_daily_quotes_for_date",
            "ts_daily_quotes",
            [_quote("000002.SZ", date(2026, 7, 18)), _quote("000003.SZ", date(2026, 7, 18))],
        ),
        (
            "replace_daily_basic_for_date",
            "ts_daily_basic",
            [_basic("000002.SZ", date(2026, 7, 18)), _basic("000003.SZ", date(2026, 7, 18))],
        ),
    ],
)
def test_replace_add_remove_rebuilds_deleted_code_in_month_only(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
    table_name: str,
    rows: list[dict[str, Any]],
) -> None:
    day = date(2026, 7, 18)
    session = _CoverageSession(deleted_codes=["000001.SZ", "000002.SZ"])
    monkeypatch.setattr(quote_writes, "session_scope", _scope(session))

    getattr(_Store(), method_name)(trade_date=day, rows=rows, minimum_rows=2)

    increment = next(
        params
        for sql, params in session.calls
        if sql.startswith("INSERT INTO data_coverage_monthly_summary") and "VALUES" in sql
    )
    assert [row["ts_code"] for row in increment] == ["000003.SZ"]
    bounded_sql, bounded_params = next(
        (sql, params)
        for sql, params in session.calls
        if f"FROM {table_name}" in sql and "GROUP BY ts_code" in sql
    )
    assert "trade_date >= :month_start" in bounded_sql and "trade_date < :next_month" in bounded_sql
    assert bounded_params == {
        "table": table_name,
        "bucket_month": date(2026, 7, 1),
        "ts_codes": ["000001.SZ"],
        "month_start": date(2026, 7, 1),
        "next_month": date(2026, 8, 1),
    }
    # Delete-before-bounded-reinsert means a removed code with no remaining source row
    # leaves no monthly bucket; a former month boundary is recomputed exactly.
    bucket_delete = next(
        sql
        for sql, _ in session.calls
        if sql.startswith("DELETE FROM data_coverage_monthly_summary") and "bucket_month" in sql
    )
    assert "ts_code = ANY(:ts_codes)" in bucket_delete


@pytest.mark.parametrize(
    "fail_on",
    ["INSERT INTO ts_adj_factors", "INSERT INTO data_coverage_monthly_summary"],
)
def test_source_or_summary_failure_rolls_back_whole_write(
    monkeypatch: pytest.MonkeyPatch,
    fail_on: str,
) -> None:
    session = _CoverageSession(fail_on=fail_on)
    outcome: dict[str, bool] = {}
    monkeypatch.setattr(quote_writes, "session_scope", _scope(session, outcome))

    with pytest.raises(RuntimeError, match="injected failure"):
        _Store().upsert_adj_factors([_adj("000001.SZ", date(2026, 7, 18))])

    assert outcome == {"rolled_back": True}
    assert any(sql.startswith("INSERT INTO ts_adj_factors") for sql, _ in session.calls)


def test_bootstrap_month_sql_is_bounded_and_uses_writer_lock_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _CoverageSession(state="BOOTSTRAPPING")
    monkeypatch.setattr(coverage_service, "session_scope", _scope(session))

    coverage_service._rebuild_month("ts_daily_quotes", date(2026, 2, 1))

    assert "pg_advisory_xact_lock_shared" in session.calls[0][0]
    month_lock = next(params for sql, params in session.calls if "pg_advisory_xact_lock(" in sql)
    assert month_lock == {
        "namespace": locks.COVERAGE_MONTH_LOCK_NAMESPACE,
        "lock_id": locks.month_lock_key("ts_daily_quotes", date(2026, 2, 1)),
    }
    aggregate_sql, aggregate_params = next(
        (sql, params) for sql, params in session.calls if "FROM ts_daily_quotes" in sql
    )
    assert "trade_date >= :month_start AND trade_date < :next_month" in aggregate_sql
    assert aggregate_params["month_start"] == date(2026, 2, 1)
    assert aggregate_params["next_month"] == date(2026, 3, 1)


def test_bootstrap_cutover_exclusive_lock_matches_writer_shared_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    writer = _CoverageSession(state="PENDING")
    coverage_repo.prepare_coverage_upsert(
        writer,
        "ts_daily_quotes",
        [_quote("000001.SZ", date(2026, 7, 18))],
    )
    cutover = _CoverageSession()
    monkeypatch.setattr(coverage_service, "session_scope", _scope(cutover))

    assert coverage_service._cutover_table("ts_daily_quotes") == 11

    writer_lock = next(params for sql, params in writer.calls if "pg_advisory_xact_lock_shared" in sql)
    cutover_lock = next(
        params
        for sql, params in cutover.calls
        if "pg_advisory_xact_lock(" in sql and params["namespace"] == locks.COVERAGE_TABLE_LOCK_NAMESPACE
    )
    assert writer_lock == cutover_lock
    assert any("status = 'READY'" in sql for sql, _ in cutover.calls)


@pytest.mark.parametrize(
    ("status", "rebuild", "expected"),
    [
        ("PENDING", False, True),
        ("FAILED", False, True),
        ("READY", False, False),
        ("READY", True, True),
        ("BOOTSTRAPPING", False, True),
    ],
)
def test_bootstrap_claim_state_machine(
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    rebuild: bool,
    expected: bool,
) -> None:
    session = _CoverageSession(state=status)
    monkeypatch.setattr(coverage_service, "session_scope", _scope(session))

    assert coverage_service._claim_bootstrap("ts_daily_quotes", rebuild=rebuild) is expected
    updates = [sql for sql, _ in session.calls if "SET status = 'BOOTSTRAPPING'" in sql]
    assert bool(updates) is expected


def test_failed_bootstrap_preserves_old_summary_and_can_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    failed: list[tuple[str, str]] = []
    cutovers: list[str] = []
    monkeypatch.setattr(coverage_service, "bootstrap_ownership", _ownership(True))
    monkeypatch.setattr(coverage_service, "_claim_bootstrap", lambda _name, rebuild: True)
    monkeypatch.setattr(coverage_service, "_legacy_bounds", lambda _name: (date(2026, 1, 1), date(2026, 1, 31)))
    monkeypatch.setattr(coverage_service, "_mark_failed", lambda name, exc: failed.append((name, str(exc))))
    monkeypatch.setattr(coverage_service, "_cutover_table", lambda name: cutovers.append(name) or 2)
    attempts = 0

    def rebuild_month(_name: str, _bucket: date) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("month failed")

    monkeypatch.setattr(coverage_service, "_rebuild_month", rebuild_month)

    with pytest.raises(RuntimeError, match="month failed"):
        coverage_service.refresh_data_coverage_summary(tables=["ts_daily_quotes"])
    assert failed == [("ts_daily_quotes", "month failed")]
    assert cutovers == []  # final summary was never deleted/replaced

    result = coverage_service.refresh_data_coverage_summary(tables=["ts_daily_quotes"])
    assert result["refreshed"] == {"ts_daily_quotes": 2}
    assert cutovers == ["ts_daily_quotes"]


def test_ready_refresh_is_noop_without_bounds_or_analyze(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coverage_service, "bootstrap_ownership", _ownership(True))
    monkeypatch.setattr(coverage_service, "_claim_bootstrap", lambda _name, rebuild: False)
    monkeypatch.setattr(
        coverage_service,
        "_legacy_bounds",
        lambda _name: pytest.fail("READY refresh must not read bootstrap bounds"),
    )
    monkeypatch.setattr(
        coverage_service,
        "_cutover_table",
        lambda _name: pytest.fail("READY refresh must not cut over"),
    )

    result = coverage_service.refresh_data_coverage_summary()

    assert result["refreshed"] == {name: 0 for name in coverage_service.COVERAGE_TABLES}


def test_active_bootstrap_owner_makes_concurrent_refresh_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coverage_service, "bootstrap_ownership", _ownership(False))
    monkeypatch.setattr(
        coverage_service,
        "_claim_bootstrap",
        lambda *_args, **_kwargs: pytest.fail("contender must not inspect or take over state"),
    )

    result = coverage_service.refresh_data_coverage_summary(tables=["ts_daily_quotes"])

    assert result["refreshed"] == {"ts_daily_quotes": 0}


def test_stale_bootstrapping_state_is_reclaimed_after_owner_exits(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _CoverageSession(state="BOOTSTRAPPING")
    cutovers: list[str] = []
    monkeypatch.setattr(coverage_service, "bootstrap_ownership", _ownership(True))
    monkeypatch.setattr(coverage_service, "session_scope", _scope(session))
    monkeypatch.setattr(coverage_service, "_legacy_bounds", lambda _name: (None, None))
    monkeypatch.setattr(coverage_service, "_cutover_table", lambda name: cutovers.append(name) or 4)

    result = coverage_service.refresh_data_coverage_summary(tables=["ts_daily_quotes"])

    assert result["refreshed"] == {"ts_daily_quotes": 4}
    assert cutovers == ["ts_daily_quotes"]
    assert any("SET status = 'BOOTSTRAPPING'" in sql for sql, _ in session.calls)


def test_generator_tables_is_consumed_once_without_losing_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    owned: list[str] = []

    @contextlib.contextmanager
    def no_active_bootstrap(table_name: str):
        owned.append(table_name)
        yield False

    monkeypatch.setattr(coverage_service, "bootstrap_ownership", no_active_bootstrap)
    requested = (name for name in ("ts_daily_basic", "ts_adj_factors"))

    result = coverage_service.refresh_data_coverage_summary(tables=requested)

    assert result["tables"] == ["ts_daily_basic", "ts_adj_factors"]
    assert owned == ["ts_daily_basic", "ts_adj_factors"]


@dataclass
class _Clock:
    value: datetime

    def __call__(self) -> datetime:
        return self.value


def test_deadline_cutoff_uses_cleanup_grace_to_commit_failed_state(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)
    clock = _Clock(now + timedelta(seconds=6))
    session = _CoverageSession(state="BOOTSTRAPPING")
    outcome: dict[str, Any] = {}

    @contextlib.contextmanager
    def cleanup_scope():
        outcome["statement_timeout_ms"] = current_statement_timeout_ms()
        try:
            yield session
            task_deadline_checkpoint("test.cleanup.before_commit")
            outcome["committed"] = True
        except Exception:
            outcome["rolled_back"] = True
            raise

    monkeypatch.setattr(coverage_service, "bootstrap_ownership", _ownership(True))
    monkeypatch.setattr(coverage_service, "_claim_bootstrap", lambda _name, rebuild: True)
    monkeypatch.setattr(coverage_service, "_legacy_bounds", lambda _name: (date(2026, 1, 1), date(2026, 1, 31)))
    monkeypatch.setattr(coverage_service, "session_scope", cleanup_scope)

    with task_statement_timeout(120_000), task_deadline_context(
        task_id=77,
        deadline_at=now + timedelta(seconds=10),
        cleanup_grace_seconds=5,
        cancellation_check=lambda: False,
        clock=clock,
    ), pytest.raises(TaskDeadlineExceeded):
        coverage_service.refresh_data_coverage_summary(
            tables=["ts_daily_quotes"],
            checkpoint=task_checkpoint,
        )

    assert outcome == {"statement_timeout_ms": 4_000, "committed": True}
    failed_update = next((sql, params) for sql, params in session.calls if "SET status = 'FAILED'" in sql)
    assert failed_update[1]["table"] == "ts_daily_quotes"


def test_force_refresh_task_payload_does_not_mean_rebuild_and_return_shape_is_stable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_refresh(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {
            "tables": ["ts_daily_quotes"],
            "refreshed": {"ts_daily_quotes": 0},
            "refreshed_at": "2026-07-18T12:00:00",
            "new_internal_field": "not projected",
        }

    monkeypatch.setattr(snapshots, "refresh_data_coverage_summary", fake_refresh)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda _stage: None)

    result = snapshots._data_coverage_summary_refresh_task(7, {"force_refresh": True})

    assert captured["rebuild"] is False
    assert result == {
        "tables": ["ts_daily_quotes"],
        "refreshed": {"ts_daily_quotes": 0},
        "refreshed_at": "2026-07-18T12:00:00",
        "required_artifacts": {
            "coverage_tables_accounted": {
                "required": True,
                "present": True,
                "actual": 1,
                "minimum": 1,
            }
        },
    }


def test_migration_104_shape_and_unique_head() -> None:
    source = Path("alembic/versions/20260718_104_data_coverage_monthly_summary.py").read_text(encoding="utf-8")
    assert 'revision: str = "20260718_104"' in source
    assert 'down_revision: str | None = "20260718_103"' in source
    assert "data_coverage_monthly_summary" in source
    assert "data_coverage_summary_state" in source
    assert "bucket_month" in source and "row_count" in source
    assert "idx_data_coverage_monthly_table_code_month" in source
    assert "PENDING" in source
    assert "ts_daily_quotes" in source and "GROUP BY" not in source and "COUNT(" not in source
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    assert script.get_heads() == ["20260902_116"]
    assert script.get_revision("20260718_105").down_revision == "20260718_104"


def test_active_coverage_source_aggregates_always_have_month_bounds() -> None:
    sources = "\n".join(
        [
            inspect.getsource(coverage_repo),
            inspect.getsource(coverage_service),
        ]
    )
    source_groups = list(re.finditer(r"GROUP BY ts_code", sources))
    assert len(source_groups) == 2
    for match in source_groups:
        sql_prefix = sources[max(0, match.start() - 700):match.start()]
        assert "trade_date >= :month_start" in sql_prefix
        assert "trade_date < :next_month" in sql_prefix
    assert "_REFRESH_SELECT" not in sources


def test_bootstrap_analyzes_monthly_and_final_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _CoverageSession()
    monkeypatch.setattr(coverage_service, "session_scope", _scope(session))

    coverage_service._analyze_summary_tables()

    assert [sql for sql, _ in session.calls] == [
        "ANALYZE data_coverage_monthly_summary",
        "ANALYZE data_coverage_summary",
    ]
