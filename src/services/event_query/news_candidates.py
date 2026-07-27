from __future__ import annotations

from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_val

__all__ = [
    'list_news_for_event_extraction',
    'list_news_for_event_extraction_by_legacy_ids',
    'list_news_for_event_extraction_by_postgres_ids',
    'list_unextracted_event_news_candidates',
    'count_unextracted_event_news_candidates',
]


def list_news_for_event_extraction(
    *,
    limit: int = 50,
    sources: list[str] | None = None,
) -> list[dict[str, Any]]:
    where = ["COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'"]
    params: dict[str, Any] = {"limit": int(limit)}
    if sources:
        where.append("a.source = ANY(:sources)")
        params["sources"] = sources
    return fetch_all(
        f"""
        SELECT
            COALESCE(a.legacy_news_id, a.id) AS id,
            a.id AS postgres_news_id,
            a.legacy_news_id,
            a.title,
            a.summary,
            a.content,
            a.source,
            a.url,
            a.published_at,
            a.sentiment,
            a.impact_level,
            a.credibility_score,
            a.news_type,
            a.source_type,
            a.language,
            a.country,
            a.source_confidence,
            a.sector_hint,
            string_agg(DISTINCT sl.ts_code, ',') AS related_ts_codes,
            string_agg(DISTINCT il.industry_name, ',') AS related_industries
        FROM news_articles a
        LEFT JOIN news_stock_links sl ON sl.news_id = a.id
        LEFT JOIN news_industry_links il ON il.news_id = a.id
        WHERE {" AND ".join(where)}
        GROUP BY a.id
        ORDER BY COALESCE(a.published_at, a.created_at) DESC
        LIMIT :limit
        """,
        params,
    )


def list_news_for_event_extraction_by_legacy_ids(news_ids: list[int]) -> list[dict[str, Any]]:
    ids = [int(item) for item in news_ids if item is not None]
    if not ids:
        return []
    return fetch_all(
        """
        SELECT
            COALESCE(a.legacy_news_id, a.id) AS id,
            a.id AS postgres_news_id,
            a.legacy_news_id,
            a.title,
            a.summary,
            a.content,
            a.source,
            a.url,
            a.published_at,
            a.sentiment,
            a.impact_level,
            a.credibility_score,
            a.news_type,
            a.source_type,
            a.language,
            a.country,
            a.source_confidence,
            a.sector_hint,
            string_agg(DISTINCT sl.ts_code, ',') AS related_ts_codes,
            string_agg(DISTINCT il.industry_name, ',') AS related_industries
        FROM news_articles a
        LEFT JOIN news_stock_links sl ON sl.news_id = a.id
        LEFT JOIN news_industry_links il ON il.news_id = a.id
        WHERE COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
          AND (a.legacy_news_id = ANY(:news_ids) OR a.id = ANY(:news_ids))
        GROUP BY a.id
        """,
        {"news_ids": ids},
    )


def list_news_for_event_extraction_by_postgres_ids(news_ids: list[int]) -> list[dict[str, Any]]:
    ids = [int(item) for item in news_ids if item is not None]
    if not ids:
        return []
    return fetch_all(
        """
        SELECT
            COALESCE(a.legacy_news_id, a.id) AS id,
            a.id AS postgres_news_id,
            a.legacy_news_id,
            a.title,
            a.summary,
            a.content,
            a.source,
            a.url,
            a.published_at,
            a.sentiment,
            a.impact_level,
            a.credibility_score,
            a.news_type,
            a.source_type,
            a.language,
            a.country,
            a.source_confidence,
            a.sector_hint,
            string_agg(DISTINCT sl.ts_code, ',') AS related_ts_codes,
            string_agg(DISTINCT il.industry_name, ',') AS related_industries
        FROM news_articles a
        LEFT JOIN news_stock_links sl ON sl.news_id = a.id
        LEFT JOIN news_industry_links il ON il.news_id = a.id
        WHERE a.id = ANY(:news_ids)
          AND COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
        GROUP BY a.id
        """,
        {"news_ids": ids},
    )


def list_unextracted_event_news_candidates(
    *,
    limit: int = 5000,
    sources: list[str] | None = None,
    start_date: Any | None = None,
    end_date: Any | None = None,
    after_news_id: int | None = None,
    exclude_group_key: str | None = None,
) -> list[dict[str, Any]]:
    where = [
        "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'",
        """
        NOT EXISTS (
            SELECT 1
            FROM event_source_links l
            WHERE l.news_id = a.id
        )
        """,
        """
        NOT EXISTS (
            SELECT 1
            FROM event_source_links l
            WHERE a.legacy_news_id IS NOT NULL
              AND l.legacy_news_id = a.legacy_news_id
        )
        """,
    ]
    params: dict[str, Any] = {"limit": max(int(limit), 1)}
    if sources:
        where.append("a.source = ANY(:sources)")
        params["sources"] = [str(source) for source in sources if str(source).strip()]
    if start_date is not None:
        where.append("COALESCE(a.published_at, a.created_at)::date >= :start_date")
        params["start_date"] = start_date
    if end_date is not None:
        where.append("COALESCE(a.published_at, a.created_at)::date <= :end_date")
        params["end_date"] = end_date
    if after_news_id is not None:
        where.append("a.id > :after_news_id")
        params["after_news_id"] = int(after_news_id)
    if exclude_group_key:
        where.append(
            """
            NOT EXISTS (
                SELECT 1
                FROM data_sync_units u
                WHERE u.group_key = :exclude_group_key
                  AND u.dataset = 'event_extraction'
                  AND u.entity_type = 'news_article'
                  AND u.entity_id = a.id::text
                  AND u.status IN ('OK', 'SKIPPED')
            )
            """
        )
        params["exclude_group_key"] = exclude_group_key
    return fetch_all(
        f"""
        WITH candidates AS (
            SELECT
                a.id AS postgres_news_id,
                a.legacy_news_id,
                a.source,
                a.published_at,
                a.created_at
            FROM news_articles a
            WHERE {" AND ".join(where)}
            ORDER BY a.id ASC
            LIMIT :limit
        )
        SELECT *
        FROM candidates
        ORDER BY postgres_news_id ASC
        """,
        params,
    )


def count_unextracted_event_news_candidates(
    *,
    sources: list[str] | None = None,
    start_date: Any | None = None,
    end_date: Any | None = None,
) -> int:
    where = [
        "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'",
        """
        NOT EXISTS (
            SELECT 1
            FROM event_source_links l
            WHERE l.news_id = a.id
        )
        """,
        """
        NOT EXISTS (
            SELECT 1
            FROM event_source_links l
            WHERE a.legacy_news_id IS NOT NULL
              AND l.legacy_news_id = a.legacy_news_id
        )
        """,
    ]
    params: dict[str, Any] = {}
    if sources:
        where.append("a.source = ANY(:sources)")
        params["sources"] = [str(source) for source in sources if str(source).strip()]
    if start_date is not None:
        where.append("COALESCE(a.published_at, a.created_at)::date >= :start_date")
        params["start_date"] = start_date
    if end_date is not None:
        where.append("COALESCE(a.published_at, a.created_at)::date <= :end_date")
        params["end_date"] = end_date
    return int(
        fetch_val(
            f"""
            SELECT COUNT(*)
            FROM news_articles a
            WHERE {" AND ".join(where)}
            """,
            params,
        )
    )
