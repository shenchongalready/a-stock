from __future__ import annotations

import json
from contextlib import nullcontext
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import fetch_one, session_scope

__all__ = [
    'existing_event_for_news_pg',
    'upsert_extracted_event_pg',
    'insert_event_entity_pg',
    'delete_events_for_legacy_news_pg',
    'delete_events_for_postgres_news_pg',
]


def existing_event_for_news_pg(*, legacy_news_id: int | None = None, postgres_news_id: int | None = None) -> dict[str, Any] | None:
    where: list[str] = []
    params: dict[str, Any] = {}
    if legacy_news_id is not None:
        where.append("legacy_news_id = :legacy_news_id")
        params["legacy_news_id"] = int(legacy_news_id)
    if postgres_news_id is not None:
        where.append("news_id = :postgres_news_id")
        params["postgres_news_id"] = int(postgres_news_id)
    if not where:
        return None
    return fetch_one(
        f"""
        SELECT event_id
        FROM event_source_links
        WHERE {" OR ".join(where)}
        ORDER BY id DESC
        LIMIT 1
        """,
        params,
    )


def upsert_extracted_event_pg(
    *,
    event: dict[str, Any],
    news: dict[str, Any],
    source_role: str = "first_seen",
    similarity_score: float = 1.0,
    session: Any | None = None,
) -> None:
    scope = nullcontext(session) if session is not None else session_scope()
    with scope as active_session:
        active_session.execute(
            text(
                """
                INSERT INTO event_records (
                    event_id, legacy_event_id, event_title, event_summary,
                    event_type, event_level, event_region, polarity, event_time,
                    event_confidence, final_confidence, affected_industries,
                    affected_topics, confidence_breakdown, metadata,
                    created_at, updated_at
                )
                VALUES (
                    :event_id, :legacy_event_id, :event_title, :event_summary,
                    :event_type, :event_level, :event_region, :polarity, :event_time,
                    :event_confidence, :final_confidence, CAST(:affected_industries AS jsonb),
                    CAST(:affected_topics AS jsonb), CAST(:confidence_breakdown AS jsonb),
                    CAST(:metadata AS jsonb), COALESCE(:created_at, now()), now()
                )
                ON CONFLICT (event_id) DO UPDATE SET
                    event_title = EXCLUDED.event_title,
                    event_summary = EXCLUDED.event_summary,
                    event_type = EXCLUDED.event_type,
                    event_level = EXCLUDED.event_level,
                    event_region = EXCLUDED.event_region,
                    polarity = EXCLUDED.polarity,
                    event_time = EXCLUDED.event_time,
                    event_confidence = EXCLUDED.event_confidence,
                    final_confidence = EXCLUDED.final_confidence,
                    affected_industries = EXCLUDED.affected_industries,
                    affected_topics = EXCLUDED.affected_topics,
                    confidence_breakdown = EXCLUDED.confidence_breakdown,
                    metadata = EXCLUDED.metadata,
                    updated_at = now()
                """
            ),
            {
                "event_id": event["event_id"],
                "legacy_event_id": event.get("legacy_event_id") or event["event_id"],
                "event_title": event.get("event_title") or "(untitled event)",
                "event_summary": event.get("event_summary"),
                "event_type": event.get("event_type"),
                "event_level": event.get("event_level"),
                "event_region": event.get("event_region"),
                "polarity": event.get("polarity"),
                "event_time": event.get("event_time"),
                "event_confidence": event.get("event_confidence"),
                "final_confidence": event.get("final_confidence"),
                "affected_industries": json.dumps(event.get("affected_industries") or [], ensure_ascii=False, default=str),
                "affected_topics": json.dumps(event.get("affected_topics") or [], ensure_ascii=False, default=str),
                "confidence_breakdown": json.dumps(event.get("confidence_breakdown") or {}, ensure_ascii=False, default=str),
                "metadata": json.dumps(event.get("metadata") or {"source": "event_extractor_service"}, ensure_ascii=False, default=str),
                "created_at": event.get("created_at"),
            },
        )
        active_session.execute(
            text(
                """
                UPDATE event_stock_impacts impacts
                SET effective_time = COALESCE(
                        (SELECT event_time FROM event_records WHERE event_id = :event_id),
                        impacts.created_at
                    ),
                    updated_at = now()
                WHERE impacts.event_id = :event_id
                  AND impacts.effective_time IS DISTINCT FROM COALESCE(
                        (SELECT event_time FROM event_records WHERE event_id = :event_id),
                        impacts.created_at
                    )
                """
            ),
            {"event_id": event["event_id"]},
        )
        news_id = news.get("postgres_news_id")
        legacy_news_id = news.get("legacy_news_id") or news.get("id")
        existing_link = active_session.execute(
            text(
                """
                SELECT id
                FROM event_source_links
                WHERE event_id = :event_id
                  AND (
                    (:news_id IS NOT NULL AND news_id = :news_id)
                    OR (:legacy_news_id IS NOT NULL AND legacy_news_id = :legacy_news_id)
                  )
                LIMIT 1
                """
            ),
            {"event_id": event["event_id"], "news_id": news_id, "legacy_news_id": legacy_news_id},
        ).scalar_one_or_none()
        if existing_link:
            active_session.execute(
                text(
                    """
                    UPDATE event_source_links
                    SET news_id = COALESCE(:news_id, news_id),
                        legacy_news_id = COALESCE(:legacy_news_id, legacy_news_id),
                        source_role = :source_role,
                        similarity_score = :similarity_score,
                        source = :source,
                        source_type = :source_type,
                        metadata = CAST(:metadata AS jsonb)
                    WHERE id = :id
                    """
                ),
                {
                    "id": int(existing_link),
                    "news_id": news_id,
                    "legacy_news_id": legacy_news_id,
                    "source_role": source_role,
                    "similarity_score": similarity_score,
                    "source": news.get("source"),
                    "source_type": news.get("source_type"),
                    "metadata": json.dumps({"source": "event_extractor_service"}, ensure_ascii=False),
                },
            )
        else:
            active_session.execute(
                text(
                    """
                    INSERT INTO event_source_links (
                        event_id, news_id, legacy_news_id, source_role,
                        similarity_score, source, source_type, metadata
                    )
                    VALUES (
                        :event_id, :news_id, :legacy_news_id, :source_role,
                        :similarity_score, :source, :source_type, CAST(:metadata AS jsonb)
                    )
                    """
                ),
                {
                    "event_id": event["event_id"],
                    "news_id": news_id,
                    "legacy_news_id": legacy_news_id,
                    "source_role": source_role,
                    "similarity_score": similarity_score,
                    "source": news.get("source"),
                    "source_type": news.get("source_type"),
                    "metadata": json.dumps({"source": "event_extractor_service"}, ensure_ascii=False),
                },
            )


def insert_event_entity_pg(
    event_id: str,
    entity_id: str,
    *,
    role: str = "mentioned",
    confidence: float = 0.70,
    session: Any | None = None,
) -> None:
    scope = nullcontext(session) if session is not None else session_scope()
    with scope as active_session:
        existing = active_session.execute(
            text(
                """
                SELECT id
                FROM event_entities
                WHERE event_id = :event_id AND entity_id = :entity_id AND role = :role
                LIMIT 1
                """
            ),
            {"event_id": event_id, "entity_id": entity_id, "role": role},
        ).scalar_one_or_none()
        if existing:
            active_session.execute(
                text("UPDATE event_entities SET confidence = :confidence WHERE id = :id"),
                {"id": int(existing), "confidence": confidence},
            )
            return
        active_session.execute(
            text(
                """
                INSERT INTO event_entities (event_id, entity_id, role, confidence, metadata)
                VALUES (:event_id, :entity_id, :role, :confidence, '{"source":"event_extractor_service"}'::jsonb)
                """
            ),
            {"event_id": event_id, "entity_id": entity_id, "role": role, "confidence": confidence},
        )


def delete_events_for_legacy_news_pg(news_id: int) -> dict[str, int]:
    return delete_events_for_postgres_news_pg(legacy_news_id=news_id)


def delete_events_for_postgres_news_pg(
    *,
    legacy_news_id: int | None = None,
    postgres_news_id: int | None = None,
) -> dict[str, int]:
    where: list[str] = []
    params: dict[str, Any] = {}
    if legacy_news_id is not None:
        where.append("legacy_news_id = :legacy_news_id")
        params["legacy_news_id"] = int(legacy_news_id)
    if postgres_news_id is not None:
        where.append("news_id = :postgres_news_id")
        params["postgres_news_id"] = int(postgres_news_id)
    if not where:
        return {"events": 0, "links": 0, "entities": 0, "impacts": 0}
    from src.services.event_query.graph_lifecycle import detach_news_source_and_cleanup_orphans

    with session_scope() as session:
        result = detach_news_source_and_cleanup_orphans(session, **params)
    return {key: int(result.get(key) or 0) for key in ("events", "links", "entities", "impacts")}
