"""Point-in-time data access for survivorship-bias-safe research."""
from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.utils.dates import flexible_date_value as date_value


def constituents_as_of(index_code: str, as_of: date | str) -> list[dict[str, Any]]:
    as_of_date = date_value(as_of)
    if as_of_date is None:
        raise ValueError(f"invalid as_of date: {as_of}")
    return fetch_all(
        """
        SELECT index_code, ts_code, weight, in_date, out_date, source, metadata
        FROM index_constituents
        WHERE index_code = :index_code
          AND in_date <= :as_of
          AND (out_date IS NULL OR :as_of < out_date)
        ORDER BY weight DESC NULLS LAST, ts_code
        """,
        {"index_code": normalize_code(index_code), "as_of": as_of_date},
    )


def constituents_between(index_code: str, start_date: date | str, end_date: date | str) -> list[dict[str, Any]]:
    """All constituents whose [in_date, out_date) interval overlaps [start, end].

    Callers slice per as-of date in memory (``in_date <= d AND (out_date IS NULL OR d < out_date)``),
    reproducing :func:`constituents_as_of` for every date in the range from a single read.
    """
    start = date_value(start_date)
    end = date_value(end_date)
    if start is None or end is None:
        raise ValueError(f"invalid date range: {start_date}..{end_date}")
    return fetch_all(
        """
        SELECT index_code, ts_code, weight, in_date, out_date, source, metadata
        FROM index_constituents
        WHERE index_code = :index_code
          AND in_date <= :end_date
          AND (out_date IS NULL OR out_date > :start_date)
        ORDER BY weight DESC NULLS LAST, ts_code
        """,
        {"index_code": normalize_code(index_code), "start_date": start, "end_date": end},
    )


def industry_as_of(ts_code: str, as_of: date | str, level: int = 1) -> dict[str, Any] | None:
    rows = industries_as_of([ts_code], as_of, level=level)
    return rows.get(normalize_code(ts_code))


def industries_as_of(ts_codes: list[str], as_of: date | str, level: int = 1) -> dict[str, dict[str, Any]]:
    as_of_date = date_value(as_of)
    if as_of_date is None:
        raise ValueError(f"invalid as_of date: {as_of}")
    codes = sorted({normalize_code(code) for code in ts_codes if normalize_code(code)})
    if not codes:
        return {}
    rows = fetch_all(
        """
        SELECT m.ts_code, m.industry_code, COALESCE(c.industry_name, m.industry_name) AS industry_name,
               m.level, m.in_date, m.out_date, m.source, m.metadata,
               c.parent_code
        FROM unnest(CAST(:ts_codes AS text[])) AS requested(ts_code)
        JOIN LATERAL (
            SELECT m.*
            FROM industry_membership m
            WHERE m.ts_code = requested.ts_code
              AND m.level = :level
              AND m.in_date <= :as_of
              AND (m.out_date IS NULL OR :as_of < m.out_date)
            ORDER BY m.in_date DESC, m.industry_code
            LIMIT 1
        ) m ON TRUE
        LEFT JOIN industry_classification c ON c.industry_code = m.industry_code
        """,
        {"ts_codes": codes, "level": int(level), "as_of": as_of_date},
    )
    return {str(row["ts_code"]): row for row in rows}


def interval_contains(in_date: date | str | None, out_date: date | str | None, as_of: date | str) -> bool:
    start = date_value(in_date)
    current = date_value(as_of)
    if start is None or current is None:
        return False
    end = date_value(out_date)
    return start <= current and (end is None or current < end)


def normalize_code(value: str) -> str:
    return str(value or "").strip().upper()
