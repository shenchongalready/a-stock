"""Exact coverage summaries backed by incrementally maintained natural-month buckets.

Daily reads and READY refreshes touch plain PostgreSQL summary tables only.  Historical
bootstrap is explicitly bounded to one natural month per transaction, avoiding the former
unbounded hypertable ``COUNT/MIN/MAX/GROUP BY`` scans.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable, Iterable

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, fetch_one, session_scope
from src.infrastructure.sql_identifiers import require_table
from src.infrastructure.task_execution_context import TaskDeadlineExceeded, task_cleanup_grace
from src.repositories.data_coverage_locking import (
    COVERAGE_TABLES,
    acquire_month_locks,
    acquire_table_lock,
    bootstrap_ownership,
    month_start,
    next_month,
)


# probe spec["table"] (no ``ts_`` prefix) → hypertable name used here / as display_table.
PROBE_TABLE_TO_HYPERTABLE: dict[str, str] = {
    "daily_quotes": "ts_daily_quotes",
    "daily_basic": "ts_daily_basic",
    "adj_factors": "ts_adj_factors",
}


def refresh_data_coverage_summary(
    tables: Iterable[str] | None = None,
    *,
    checkpoint: Callable[[str], None] | None = None,
    rebuild: bool = False,
) -> dict[str, Any]:
    """Bootstrap PENDING/FAILED tables by bounded month; READY is a cheap no-op.

    ``rebuild`` is the sole explicit full rebuild switch.  Legacy ``force_refresh`` task
    payloads are intentionally not mapped to it.
    """
    requested = None if tables is None else set(tables)
    targets = (
        COVERAGE_TABLES
        if requested is None
        else tuple(name for name in COVERAGE_TABLES if name in requested)
    )
    refreshed: dict[str, int] = {}
    for name in targets:
        with bootstrap_ownership(name) as owns_bootstrap:
            if not owns_bootstrap or not _claim_bootstrap(name, rebuild=rebuild):
                refreshed[name] = 0
                continue
            try:
                earliest, latest = _legacy_bounds(name)
                for bucket in _natural_months(earliest, latest):
                    if checkpoint is not None:
                        checkpoint(f"coverage_summary.{name}.{bucket:%Y%m}.before")
                    _rebuild_month(name, bucket)
                refreshed[name] = _cutover_table(name)
            except TaskDeadlineExceeded as exc:
                _mark_failed_with_cleanup_budget(name, exc)
                raise
            except Exception as exc:
                _mark_failed_with_cleanup_budget(name, exc)
                raise
    return {
        "tables": list(targets),
        "refreshed": refreshed,
        "refreshed_at": datetime.now().isoformat(timespec="seconds"),
    }


def _claim_bootstrap(table_name: str, *, rebuild: bool) -> bool:
    table = require_table(table_name, allowed=COVERAGE_TABLES)
    with session_scope() as session:
        acquire_table_lock(session, table, exclusive=True)
        session.execute(
            text(
                """
                INSERT INTO data_coverage_summary_state (table_name, status, updated_at)
                VALUES (:table, 'PENDING', now())
                ON CONFLICT (table_name) DO NOTHING
                """
            ),
            {"table": table},
        )
        row = session.execute(
            text("SELECT status FROM data_coverage_summary_state WHERE table_name = :table FOR UPDATE"),
            {"table": table},
        ).mappings().one()
        status = str(row["status"] or "PENDING").upper()
        # The caller already owns the session-level bootstrap lock.  Therefore a
        # BOOTSTRAPPING row with no competing owner is stale after a dead process
        # and is deliberately reclaimed here.
        if status == "READY" and not rebuild:
            return False
        session.execute(
            text(
                """
                UPDATE data_coverage_summary_state
                SET status = 'BOOTSTRAPPING', started_at = now(), completed_at = NULL,
                    updated_at = now(), error = NULL
                WHERE table_name = :table
                """
            ),
            {"table": table},
        )
    return True


def _legacy_bounds(table_name: str) -> tuple[date | None, date | None]:
    row = fetch_one(
        """
        SELECT MIN(earliest) AS earliest, MAX(latest) AS latest
        FROM data_coverage_summary
        WHERE table_name = :table
        """,
        {"table": table_name},
    ) or {}
    return row.get("earliest"), row.get("latest")


def _natural_months(earliest: date | None, latest: date | None) -> tuple[date, ...]:
    if earliest is None or latest is None or earliest > latest:
        return ()
    current = month_start(earliest)
    end = month_start(latest)
    months: list[date] = []
    while current <= end:
        months.append(current)
        current = next_month(current)
    return tuple(months)


def _rebuild_month(table_name: str, bucket_month: date) -> None:
    table = require_table(table_name, allowed=COVERAGE_TABLES)
    start = month_start(bucket_month)
    end = next_month(start)
    with session_scope() as session:
        acquire_table_lock(session, table, exclusive=False)
        acquire_month_locks(session, table, [start])
        session.execute(
            text(
                """
                DELETE FROM data_coverage_monthly_summary
                WHERE table_name = :table AND bucket_month = :bucket_month
                """
            ),
            {"table": table, "bucket_month": start},
        )
        session.execute(
            text(
                f"""
                INSERT INTO data_coverage_monthly_summary (
                    table_name, bucket_month, ts_code, earliest, latest, row_count, updated_at
                )
                SELECT :table, :bucket_month, ts_code,
                       MIN(trade_date), MAX(trade_date), COUNT(*), now()
                FROM {table}
                WHERE trade_date >= :month_start AND trade_date < :next_month
                GROUP BY ts_code
                """
            ),
            {
                "table": table,
                "bucket_month": start,
                "month_start": start,
                "next_month": end,
            },
        )


def _cutover_table(table_name: str) -> int:
    table = require_table(table_name, allowed=COVERAGE_TABLES)
    with session_scope() as session:
        acquire_table_lock(session, table, exclusive=True)
        session.execute(
            text("DELETE FROM data_coverage_summary WHERE table_name = :table"),
            {"table": table},
        )
        result = session.execute(
            text(
                """
                INSERT INTO data_coverage_summary (
                    table_name, ts_code, earliest, latest, row_count, updated_at
                )
                SELECT table_name, ts_code, MIN(earliest), MAX(latest), SUM(row_count), now()
                FROM data_coverage_monthly_summary
                WHERE table_name = :table
                GROUP BY table_name, ts_code
                """
            ),
            {"table": table},
        )
        # Keep ANALYZE inside the cutover transaction: failure rolls back the final
        # summary replacement, preserving the previous readable snapshot.
        _analyze_summary_tables(session)
        session.execute(
            text(
                """
                UPDATE data_coverage_summary_state
                SET status = 'READY', completed_at = now(), updated_at = now(), error = NULL
                WHERE table_name = :table
                """
            ),
            {"table": table},
        )
        return int(getattr(result, "rowcount", 0) or 0)


def _mark_failed(table_name: str, exc: Exception) -> None:
    with session_scope() as session:
        session.execute(
            text(
                """
                UPDATE data_coverage_summary_state
                SET status = 'FAILED', updated_at = now(), error = :error
                WHERE table_name = :table
                """
            ),
            {"table": table_name, "error": str(exc)[:2000]},
        )


def _mark_failed_with_cleanup_budget(table_name: str, exc: Exception) -> None:
    if isinstance(exc, TaskDeadlineExceeded):
        with task_cleanup_grace(exc):
            _mark_failed(table_name, exc)
        return
    try:
        _mark_failed(table_name, exc)
    except TaskDeadlineExceeded as cutoff:
        # A DB error can arrive just as the normal cutoff expires.  The first
        # terminal-state transaction rolled back; retry it inside real deadline.
        with task_cleanup_grace(cutoff):
            _mark_failed(table_name, exc)


def _analyze_summary_tables(session: Any | None = None) -> None:
    if session is not None:
        session.execute(text("ANALYZE data_coverage_monthly_summary"))
        session.execute(text("ANALYZE data_coverage_summary"))
        return
    with session_scope() as owned_session:
        _analyze_summary_tables(owned_session)


def read_coverage_summary(table_name: str, ts_code: str) -> dict[str, Any] | None:
    """PK read for the readiness probe. Returns ``{row_count, earliest, latest, updated_at}``
    or ``None`` (no row → caller treats as count=0 → FAIL)."""
    if table_name not in COVERAGE_TABLES:
        return None
    return fetch_one(
        """
        SELECT row_count, earliest, latest, updated_at
        FROM data_coverage_summary
        WHERE table_name = :t AND ts_code = :c
        """,
        {"t": table_name, "c": ts_code},
    )


def coverage_summary_status() -> dict[str, Any]:
    """Ops/freshness view: per-table code count + last refresh + latest data date.

    Exposes ``updated_at`` so a stalled refresh is visible (DoD: ``stale 可见``), without
    changing the probe's output contract.
    """
    rows = fetch_all(
        """
        SELECT table_name,
               COUNT(*) AS codes,
               MAX(updated_at) AS last_refreshed,
               MAX(latest) AS latest_data
        FROM data_coverage_summary
        GROUP BY table_name
        """,
    )
    by_table = {
        str(r["table_name"]): {
            "codes": int(r["codes"] or 0),
            "last_refreshed": r["last_refreshed"].isoformat() if r.get("last_refreshed") else None,
            "latest_data": r["latest_data"].isoformat() if r.get("latest_data") else None,
        }
        for r in rows
    }
    return {"tables": {name: by_table.get(name) for name in COVERAGE_TABLES}}
