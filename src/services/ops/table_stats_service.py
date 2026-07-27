from __future__ import annotations

from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import session_scope
from src.infrastructure.sql_identifiers import require_column, require_table


def fast_table_summary(*, table: str, date_column: str) -> dict[str, Any]:
    """Return page-friendly table stats without scanning every row.

    Exact COUNT/MIN/MAX over hypertables is expensive enough to hurt polling
    dashboards. This helper keeps the boundary dates exact via indexed ORDER BY
    LIMIT 1, while row_count is an estimate from PostgreSQL/Timescale catalog
    stats. Use reconciliation services for full exact audits.
    """

    table = require_table(table)
    date_column = require_column(table, date_column)
    with session_scope() as session:
        exists = session.execute(text("SELECT to_regclass(:table_name)"), {"table_name": f"public.{table}"}).scalar_one_or_none()
        if not exists:
            return {
                "exists": False,
                "earliest": None,
                "latest": None,
                "row_count": 0,
                "row_count_estimated": True,
            }
        has_rows = bool(session.execute(text(f"SELECT 1 FROM {table} LIMIT 1")).scalar_one_or_none())
        estimated = _estimated_row_count(session, table)
        earliest = None
        latest = None
        if has_rows:
            earliest = session.execute(
                text(f"SELECT {date_column} FROM {table} ORDER BY {date_column} ASC LIMIT 1")
            ).scalar_one_or_none()
            latest = session.execute(
                text(f"SELECT {date_column} FROM {table} ORDER BY {date_column} DESC LIMIT 1")
            ).scalar_one_or_none()
    return {
        "exists": True,
        "earliest": earliest,
        "latest": latest,
        "row_count": estimated if estimated > 0 or not has_rows else 1,
        "row_count_estimated": True,
    }


def _estimated_row_count(session: Any, table: str) -> int:
    chunk_rows = session.execute(
        text(
            """
            SELECT COALESCE(SUM(GREATEST(c.reltuples, 0))::bigint, 0)
            FROM timescaledb_information.chunks ch
            JOIN pg_class c ON c.relname = ch.chunk_name
            JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = ch.chunk_schema
            WHERE ch.hypertable_schema = 'public'
              AND ch.hypertable_name = :table_name
            """
        ),
        {"table_name": table},
    ).scalar_one_or_none()
    if int(chunk_rows or 0) > 0:
        return int(chunk_rows or 0)
    parent_rows = session.execute(
        text("SELECT GREATEST(reltuples, 0)::bigint FROM pg_class WHERE oid = to_regclass(:table_name)"),
        {"table_name": f"public.{table}"},
    ).scalar_one_or_none()
    return int(parent_rows or 0)
