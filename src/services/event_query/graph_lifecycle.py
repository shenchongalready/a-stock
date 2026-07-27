from __future__ import annotations

from typing import Any

from sqlalchemy import text


def detach_news_source_and_cleanup_orphans(
    session: Any,
    *,
    legacy_news_id: int | None = None,
    postgres_news_id: int | None = None,
) -> dict[str, int]:
    """Detach one article source and delete only events left without an ACTIVE source.

    The caller owns the transaction.  Keeping this helper session-aware is the
    atomicity boundary used by revision, retraction and legacy compatibility
    facades; it must never open a nested ``session_scope``.
    """
    where: list[str] = []
    params: dict[str, Any] = {}
    if legacy_news_id is not None:
        where.append("legacy_news_id = :legacy_news_id")
        params["legacy_news_id"] = int(legacy_news_id)
    if postgres_news_id is not None:
        where.append("news_id = :postgres_news_id")
        params["postgres_news_id"] = int(postgres_news_id)
    if not where:
        return {"events": 0, "links": 0, "entities": 0, "impacts": 0, "returns": 0, "narratives": 0}

    target_links = session.execute(
        text(
            f"""
            SELECT id, event_id
            FROM event_source_links
            WHERE {" OR ".join(where)}
            ORDER BY id
            FOR UPDATE
            """
        ),
        params,
    ).mappings().all()
    link_ids = [int(row["id"]) for row in target_links]
    event_ids = sorted({str(row["event_id"]) for row in target_links if row.get("event_id")})
    if not link_ids:
        return {"events": 0, "links": 0, "entities": 0, "impacts": 0, "returns": 0, "narratives": 0}

    links = int(
        session.execute(
            text("DELETE FROM event_source_links WHERE id = ANY(:link_ids)"),
            {"link_ids": link_ids},
        ).rowcount
        or 0
    )
    orphan_ids = [
        str(row[0])
        for row in session.execute(
            text(
                """
                SELECT e.event_id
                FROM event_records e
                WHERE e.event_id = ANY(:event_ids)
                  AND NOT EXISTS (
                      SELECT 1
                      FROM event_source_links remaining
                      JOIN news_articles source_article
                        ON source_article.id = remaining.news_id
                        OR (
                            remaining.news_id IS NULL
                            AND remaining.legacy_news_id IS NOT NULL
                            AND source_article.legacy_news_id = remaining.legacy_news_id
                        )
                      WHERE remaining.event_id = e.event_id
                        AND COALESCE(source_article.source_status, 'ACTIVE') = 'ACTIVE'
                  )
                ORDER BY e.event_id
                FOR UPDATE
                """
            ),
            {"event_ids": event_ids},
        ).all()
    ]
    if not orphan_ids:
        return {"events": 0, "links": links, "entities": 0, "impacts": 0, "returns": 0, "narratives": 0}

    session.execute(
        text("SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0")
    )
    returns = int(
        session.execute(
            text("DELETE FROM ts_event_returns WHERE event_id = ANY(:event_ids)"),
            {"event_ids": orphan_ids},
        ).rowcount
        or 0
    )
    impacts = int(
        session.execute(
            text("DELETE FROM event_stock_impacts WHERE event_id = ANY(:event_ids)"),
            {"event_ids": orphan_ids},
        ).rowcount
        or 0
    )
    entities = int(
        session.execute(
            text("DELETE FROM event_entities WHERE event_id = ANY(:event_ids)"),
            {"event_ids": orphan_ids},
        ).rowcount
        or 0
    )
    orphan_links = int(
        session.execute(
            text("DELETE FROM event_source_links WHERE event_id = ANY(:event_ids)"),
            {"event_ids": orphan_ids},
        ).rowcount
        or 0
    )
    narratives = int(
        session.execute(
            text(
                """
                UPDATE event_narratives n
                SET member_event_ids = (
                        SELECT COALESCE(json_agg(member.value ORDER BY member.ordinality), '[]'::json)
                        FROM json_array_elements_text(n.member_event_ids)
                             WITH ORDINALITY AS member(value, ordinality)
                        WHERE member.value <> ALL(:event_ids)
                    ),
                    updated_at = now()
                WHERE EXISTS (
                    SELECT 1
                    FROM json_array_elements_text(n.member_event_ids) AS member(value)
                    WHERE member.value = ANY(:event_ids)
                )
                """
            ),
            {"event_ids": orphan_ids},
        ).rowcount
        or 0
    )
    events = int(
        session.execute(
            text("DELETE FROM event_records WHERE event_id = ANY(:event_ids)"),
            {"event_ids": orphan_ids},
        ).rowcount
        or 0
    )
    return {
        "events": events,
        "links": links + orphan_links,
        "entities": entities,
        "impacts": impacts,
        "returns": returns,
        "narratives": narratives,
    }


__all__ = ["detach_news_source_and_cleanup_orphans"]
