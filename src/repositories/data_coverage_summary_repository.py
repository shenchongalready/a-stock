"""Transactional maintenance primitives for exact market-data coverage summaries.

The three source hypertables are never aggregated without a natural-month predicate.
Online writers hold a shared table advisory lock plus sorted month locks; bootstrap
cutover takes the matching exclusive table lock after all month buckets are ready.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable

from src.repositories.data_coverage_locking import (
    CoverageKey,
    acquire_month_locks,
    acquire_table_lock,
    coverage_keys,
    coverage_table,
    month_start,
    next_month,
)
from src.repositories.timescale_common import _sql
from src.utils.dates import flexible_date_value


@dataclass(frozen=True)
class CoverageUpsertPlan:
    table_name: str
    keys: tuple[CoverageKey, ...]
    existing_keys: frozenset[CoverageKey]

    @property
    def new_keys(self) -> tuple[CoverageKey, ...]:
        return tuple(key for key in self.keys if key not in self.existing_keys)

    @property
    def touched_codes(self) -> tuple[str, ...]:
        return tuple(sorted({key.ts_code for key in self.keys}))


def prepare_coverage_upsert(
    session: Any,
    table_name: str,
    rows: Iterable[dict[str, Any]],
) -> CoverageUpsertPlan:
    table = coverage_table(table_name)
    keys = coverage_keys(rows)
    months = {month_start(key.trade_date) for key in keys}
    acquire_table_lock(session, table, exclusive=False)
    acquire_month_locks(session, table, months)
    existing = _load_existing_keys(session, table, keys)
    return CoverageUpsertPlan(table, keys, frozenset(existing))


def finish_coverage_upsert(session: Any, plan: CoverageUpsertPlan) -> None:
    _increment_monthly_rows(session, plan.table_name, plan.new_keys)
    refresh_touched_final_summary(session, plan.table_name, plan.touched_codes)


def finish_coverage_replace(
    session: Any,
    table_name: str,
    *,
    trade_date: date,
    old_codes: Iterable[str],
    new_codes: Iterable[str],
) -> None:
    table = coverage_table(table_name)
    old = {str(code).strip().upper() for code in old_codes if str(code).strip()}
    new = {str(code).strip().upper() for code in new_codes if str(code).strip()}
    added = new - old
    removed = old - new
    _increment_monthly_rows(
        session,
        table,
        tuple(CoverageKey(code, trade_date) for code in sorted(added)),
    )
    if removed:
        rebuild_month_codes(
            session,
            table,
            bucket_month=month_start(trade_date),
            ts_codes=sorted(removed),
        )
    refresh_touched_final_summary(session, table, sorted(old | new))


def rebuild_month_codes(
    session: Any,
    table_name: str,
    *,
    bucket_month: date,
    ts_codes: Iterable[str],
) -> None:
    table = coverage_table(table_name)
    codes = sorted({str(code).strip().upper() for code in ts_codes if str(code).strip()})
    if not codes:
        return
    start = month_start(bucket_month)
    end = next_month(start)
    params = {"table": table, "bucket_month": start, "ts_codes": codes}
    session.execute(
        _sql(
            """
            DELETE FROM data_coverage_monthly_summary
            WHERE table_name = :table
              AND bucket_month = :bucket_month
              AND ts_code = ANY(:ts_codes)
            """
        ),
        params,
    )
    session.execute(
        _sql(
            f"""
            INSERT INTO data_coverage_monthly_summary (
                table_name, bucket_month, ts_code, earliest, latest, row_count, updated_at
            )
            SELECT :table, :bucket_month, ts_code,
                   MIN(trade_date), MAX(trade_date), COUNT(*), now()
            FROM {table}
            WHERE trade_date >= :month_start
              AND trade_date < :next_month
              AND ts_code = ANY(:ts_codes)
            GROUP BY ts_code
            """
        ),
        {**params, "month_start": start, "next_month": end},
    )


def refresh_touched_final_summary(
    session: Any,
    table_name: str,
    ts_codes: Iterable[str],
) -> None:
    table = coverage_table(table_name)
    codes = sorted({str(code).strip().upper() for code in ts_codes if str(code).strip()})
    if not codes or _coverage_state(session, table) != "READY":
        return
    params = {"table": table, "ts_codes": codes}
    session.execute(
        _sql(
            """
            DELETE FROM data_coverage_summary AS final
            WHERE final.table_name = :table
              AND final.ts_code = ANY(:ts_codes)
              AND NOT EXISTS (
                  SELECT 1
                  FROM data_coverage_monthly_summary AS monthly
                  WHERE monthly.table_name = final.table_name
                    AND monthly.ts_code = final.ts_code
              )
            """
        ),
        params,
    )
    session.execute(
        _sql(
            """
            INSERT INTO data_coverage_summary (
                table_name, ts_code, earliest, latest, row_count, updated_at
            )
            SELECT table_name, ts_code, MIN(earliest), MAX(latest), SUM(row_count), now()
            FROM data_coverage_monthly_summary
            WHERE table_name = :table AND ts_code = ANY(:ts_codes)
            GROUP BY table_name, ts_code
            ON CONFLICT (table_name, ts_code) DO UPDATE SET
                earliest = EXCLUDED.earliest,
                latest = EXCLUDED.latest,
                row_count = EXCLUDED.row_count,
                updated_at = EXCLUDED.updated_at
            """
        ),
        params,
    )


def _load_existing_keys(
    session: Any,
    table_name: str,
    keys: Iterable[CoverageKey],
) -> set[CoverageKey]:
    table = coverage_table(table_name)
    grouped: dict[date, set[str]] = defaultdict(set)
    for key in keys:
        grouped[month_start(key.trade_date)].add(key.ts_code)
    existing: set[CoverageKey] = set()
    for start in sorted(grouped):
        rows = session.execute(
            _sql(
                f"""
                SELECT ts_code, trade_date
                FROM {table}
                WHERE trade_date >= :month_start
                  AND trade_date < :next_month
                  AND ts_code = ANY(:ts_codes)
                """
            ),
            {
                "month_start": start,
                "next_month": next_month(start),
                "ts_codes": sorted(grouped[start]),
            },
        ).mappings().all()
        requested = {key for key in keys if month_start(key.trade_date) == start}
        for row in rows:
            parsed = flexible_date_value(row.get("trade_date"))
            key = CoverageKey(str(row.get("ts_code") or "").upper(), parsed) if parsed else None
            if key in requested:
                existing.add(key)
    return existing


def _increment_monthly_rows(
    session: Any,
    table_name: str,
    keys: Iterable[CoverageKey],
) -> None:
    table = coverage_table(table_name)
    grouped: dict[tuple[date, str], list[date]] = defaultdict(list)
    for key in keys:
        grouped[(month_start(key.trade_date), key.ts_code)].append(key.trade_date)
    if not grouped:
        return
    params = [
        {
            "table": table,
            "bucket_month": bucket,
            "ts_code": code,
            "earliest": min(dates),
            "latest": max(dates),
            "row_count": len(dates),
        }
        for (bucket, code), dates in sorted(grouped.items())
    ]
    session.execute(
        _sql(
            """
            INSERT INTO data_coverage_monthly_summary (
                table_name, bucket_month, ts_code, earliest, latest, row_count, updated_at
            ) VALUES (
                :table, :bucket_month, :ts_code, :earliest, :latest, :row_count, now()
            )
            ON CONFLICT (table_name, bucket_month, ts_code) DO UPDATE SET
                earliest = LEAST(data_coverage_monthly_summary.earliest, EXCLUDED.earliest),
                latest = GREATEST(data_coverage_monthly_summary.latest, EXCLUDED.latest),
                row_count = data_coverage_monthly_summary.row_count + EXCLUDED.row_count,
                updated_at = now()
            """
        ),
        params,
    )


def _coverage_state(session: Any, table_name: str) -> str:
    row = session.execute(
        _sql("SELECT status FROM data_coverage_summary_state WHERE table_name = :table"),
        {"table": table_name},
    ).mappings().one_or_none()
    return str((row or {}).get("status") or "PENDING").upper()
