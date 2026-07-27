from __future__ import annotations

from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, session_scope
from src.services.shared.confidence_engine import SOURCE_PROFILES

__all__ = [
    '_source_priority_case',
    'event_graph_ready',
    'list_events',
    'list_events_by_ids',
]


def _source_priority_case(alias: str = "l") -> str:
    cases = " ".join(
        f"WHEN '{source}' THEN {int(profile['priority'])}"
        for source, profile in SOURCE_PROFILES.items()
    )
    return f"CASE {alias}.source {cases} ELSE 10 END"


def event_graph_ready() -> bool:
    try:
        with session_scope() as session:
            exists = session.execute(text("SELECT to_regclass('public.event_stock_impacts')")).scalar_one_or_none()
            if not exists:
                return False
            return int(session.execute(text("SELECT COUNT(*) FROM event_records")).scalar_one()) > 0
    except Exception:
        return False


def list_events(*, limit: int = 50) -> list[dict[str, Any]]:
    source_priority_sql = _source_priority_case("l")
    return fetch_all(
        f"""
        SELECT e.*, src.sources, src.source_priority
        FROM event_records e
        LEFT JOIN (
            SELECT l.event_id,
                   string_agg(DISTINCT CAST(l.source AS VARCHAR), ',') AS sources,
                   MAX({source_priority_sql}) AS source_priority
            FROM event_source_links l
            GROUP BY l.event_id
        ) src ON src.event_id = e.event_id
        ORDER BY COALESCE(e.final_confidence, 0) DESC,
                 COALESCE(e.event_time, e.created_at) DESC
        LIMIT :limit
        """,
        {"limit": limit},
    )


def list_events_by_ids(event_ids: list[str], *, session: Any | None = None) -> list[dict[str, Any]]:
    ids = [str(item) for item in event_ids if item]
    if not ids:
        return []
    sql = """
        SELECT *
        FROM event_records
        WHERE event_id = ANY(:event_ids)
    """
    params = {"event_ids": ids}
    if session is not None:
        return [dict(row) for row in session.execute(text(sql), params).mappings().all()]
    return fetch_all(sql, params)
