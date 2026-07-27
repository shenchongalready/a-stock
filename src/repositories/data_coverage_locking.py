"""Stable lock protocol and date keys for coverage-summary writers/bootstrap."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Iterator

from src.infrastructure.postgres import get_engine
from src.infrastructure.sql_identifiers import require_table
from src.infrastructure.task_execution_context import current_statement_timeout_ms
from src.repositories.timescale_common import _sql
from src.utils.dates import flexible_date_value


COVERAGE_TABLES: tuple[str, ...] = (
    "ts_daily_quotes",
    "ts_daily_basic",
    "ts_adj_factors",
)

# Protocol constants: changing them would let old and new workers mutate concurrently.
COVERAGE_TABLE_LOCK_NAMESPACE = 1_128_708_167  # ASCII-ish "CVRG"
COVERAGE_MONTH_LOCK_NAMESPACE = 1_128_711_502  # ASCII-ish "CVMN"
COVERAGE_BOOTSTRAP_LOCK_NAMESPACE = 1_128_710_743  # ASCII-ish "CVOW"
COVERAGE_TABLE_LOCK_IDS: dict[str, int] = {
    "ts_daily_quotes": 1,
    "ts_daily_basic": 2,
    "ts_adj_factors": 3,
}
_MONTH_KEY_MULTIPLIER = 1_000_000
_BOOTSTRAP_UNLOCK_TIMEOUT_MS = 1_000


@dataclass(frozen=True, order=True)
class CoverageKey:
    ts_code: str
    trade_date: date


def coverage_keys(rows: Iterable[dict[str, Any]]) -> tuple[CoverageKey, ...]:
    keys: set[CoverageKey] = set()
    for row in rows:
        code = str(row.get("ts_code") or "").strip().upper()
        if not code:
            continue
        trade_date = flexible_date_value(row.get("trade_date"))
        if trade_date is None:
            raise ValueError(f"invalid coverage trade_date for {code}: {row.get('trade_date')}")
        keys.add(CoverageKey(code, trade_date))
    return tuple(sorted(keys, key=lambda item: (item.trade_date, item.ts_code)))


def month_start(value: date) -> date:
    return value.replace(day=1)


def next_month(value: date) -> date:
    start = month_start(value)
    if start.month == 12:
        return date(start.year + 1, 1, 1)
    return date(start.year, start.month + 1, 1)


def month_lock_key(table_name: str, bucket_month: date) -> int:
    table = coverage_table(table_name)
    start = month_start(bucket_month)
    month_id = start.year * 100 + start.month
    return COVERAGE_TABLE_LOCK_IDS[table] * _MONTH_KEY_MULTIPLIER + month_id


def acquire_table_lock(session: Any, table_name: str, *, exclusive: bool) -> None:
    table = coverage_table(table_name)
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    session.execute(
        _sql(f"SELECT {function}(:namespace, :lock_id)"),
        {
            "namespace": COVERAGE_TABLE_LOCK_NAMESPACE,
            "lock_id": COVERAGE_TABLE_LOCK_IDS[table],
        },
    )


def acquire_month_locks(session: Any, table_name: str, months: Iterable[date]) -> None:
    table = coverage_table(table_name)
    for bucket in sorted({month_start(value) for value in months}):
        session.execute(
            _sql("SELECT pg_advisory_xact_lock(:namespace, :lock_id)"),
            {
                "namespace": COVERAGE_MONTH_LOCK_NAMESPACE,
                "lock_id": month_lock_key(table, bucket),
            },
        )


@contextmanager
def bootstrap_ownership(table_name: str) -> Iterator[bool]:
    """Hold a cross-process session lock for one table's complete bootstrap run.

    ``pg_try_advisory_lock`` makes contenders no-op.  A dead process loses its
    PostgreSQL session, so a later caller can take over a stale BOOTSTRAPPING state.
    """
    table = coverage_table(table_name)
    connection = get_engine().connect()
    acquired = False
    try:
        statement_timeout_ms = current_statement_timeout_ms()
        if statement_timeout_ms is not None:
            connection.execute(
                _sql("SELECT set_config('statement_timeout', :timeout_ms, true)"),
                {"timeout_ms": str(statement_timeout_ms)},
            )
        acquired = bool(
            connection.execute(
                _sql("SELECT pg_try_advisory_lock(:namespace, :lock_id)"),
                {
                    "namespace": COVERAGE_BOOTSTRAP_LOCK_NAMESPACE,
                    "lock_id": COVERAGE_TABLE_LOCK_IDS[table],
                },
            ).scalar_one()
        )
        connection.commit()
        yield acquired
    finally:
        if acquired:
            try:
                connection.execute(
                    _sql("SELECT set_config('statement_timeout', :timeout_ms, true)"),
                    {"timeout_ms": str(_BOOTSTRAP_UNLOCK_TIMEOUT_MS)},
                )
                connection.execute(
                    _sql("SELECT pg_advisory_unlock(:namespace, :lock_id)"),
                    {
                        "namespace": COVERAGE_BOOTSTRAP_LOCK_NAMESPACE,
                        "lock_id": COVERAGE_TABLE_LOCK_IDS[table],
                    },
                )
                connection.commit()
            except Exception:
                # Closing a pooled connection would retain a session lock.  Invalidate
                # the physical connection on cleanup failure so PostgreSQL releases it.
                connection.invalidate()
        connection.close()


def coverage_table(table_name: str) -> str:
    return require_table(table_name, allowed=COVERAGE_TABLES)
