from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import execute, fetch_all, session_scope

__all__ = [
    'list_announcement_insights_pg',
    'list_unparsed_announcement_news_pg',
    'upsert_announcement_insight_pg',
    'bulk_upsert_announcement_insights_pg',
]


def list_announcement_insights_pg(ts_code: str, *, limit: int = 20) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT *
        FROM announcement_insights
        WHERE ts_code = :ts_code
        ORDER BY parsed_at DESC NULLS LAST, id DESC
        LIMIT :limit
        """,
        {"ts_code": ts_code.upper(), "limit": limit},
    )


def list_unparsed_announcement_news_pg(
    *,
    ts_code: str | None = None,
    limit: int = 200,
    exclude_group_key: str | None = None,
    after_news_id: int | None = None,
) -> list[dict[str, Any]]:
    where = [
        "a.source = 'cninfo'",
        "NOT EXISTS (SELECT 1 FROM announcement_insights ins WHERE ins.news_id = a.id)",
        "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'",
    ]
    params: dict[str, Any] = {"limit": int(limit)}
    if ts_code:
        where.append(
            """
            EXISTS (
                SELECT 1
                FROM news_stock_links sl_filter
                WHERE sl_filter.news_id = a.id
                  AND sl_filter.ts_code = :ts_code
            )
            """
        )
        params["ts_code"] = ts_code.upper()
    if after_news_id is not None:
        where.append("a.id > :after_news_id")
        params["after_news_id"] = int(after_news_id)
    if exclude_group_key:
        where.append(
            """
            NOT EXISTS (
                SELECT 1
                FROM data_sync_units du
                WHERE du.group_key = :exclude_group_key
                  AND du.dataset = 'announcement_insights'
                  AND du.entity_id = a.id::text
                  AND du.status IN ('OK', 'FAILED', 'SKIPPED')
            )
            """
        )
        params["exclude_group_key"] = exclude_group_key
    return fetch_all(
        f"""
        WITH candidates AS (
            SELECT
                a.id,
                a.legacy_news_id,
                a.title,
                a.summary,
                a.content,
                a.source,
                a.url,
                a.published_at,
                a.news_type,
                a.source_type,
                a.language,
                a.country,
                a.source_confidence
            FROM news_articles a
            WHERE {" AND ".join(where)}
            ORDER BY a.id ASC
            LIMIT :limit
        )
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
            a.news_type,
            a.source_type,
            a.language,
            a.country,
            a.source_confidence,
            (
                SELECT string_agg(DISTINCT sl.ts_code, ',')
                FROM news_stock_links sl
                WHERE sl.news_id = a.id
            ) AS related_ts_codes,
            (
                SELECT string_agg(DISTINCT sl.stock_name, ',')
                FROM news_stock_links sl
                WHERE sl.news_id = a.id
            ) AS stock_name
        FROM candidates a
        ORDER BY a.id ASC
        """,
        params,
    )


def upsert_announcement_insight_pg(insight: dict[str, Any], news: dict[str, Any]) -> dict[str, Any] | None:
    news_id = news.get("postgres_news_id")
    legacy_news_id = news.get("legacy_news_id") or news.get("id")
    with session_scope() as session:
        if news_id is None and legacy_news_id is not None:
            news_id = session.execute(
                text("SELECT id FROM news_articles WHERE legacy_news_id = :legacy_news_id LIMIT 1"),
                {"legacy_news_id": int(legacy_news_id)},
            ).scalar_one_or_none()
        if news_id is None:
            return None
        row = session.execute(
            text(
                """
                INSERT INTO announcement_insights (
                    legacy_news_id, news_id, announcement_id, ts_code, stock_name,
                    announcement_type, title, key_points, metrics, risk_level,
                    parsed_at, created_at, updated_at
                )
                VALUES (
                    :legacy_news_id, :news_id, :announcement_id, :ts_code, :stock_name,
                    :announcement_type, :title, CAST(:key_points AS jsonb),
                    CAST(:metrics AS jsonb), :risk_level, now(), now(), now()
                )
                ON CONFLICT (news_id) WHERE news_id IS NOT NULL DO UPDATE SET
                    legacy_news_id = EXCLUDED.legacy_news_id,
                    announcement_id = EXCLUDED.announcement_id,
                    ts_code = EXCLUDED.ts_code,
                    stock_name = EXCLUDED.stock_name,
                    announcement_type = EXCLUDED.announcement_type,
                    title = EXCLUDED.title,
                    key_points = EXCLUDED.key_points,
                    metrics = EXCLUDED.metrics,
                    risk_level = EXCLUDED.risk_level,
                    parsed_at = now(),
                    updated_at = now()
                RETURNING *
                """
            ),
            {
                "legacy_news_id": int(legacy_news_id) if legacy_news_id is not None else None,
                "news_id": int(news_id),
                "announcement_id": insight.get("announcement_id"),
                "ts_code": insight.get("ts_code"),
                "stock_name": insight.get("stock_name"),
                "announcement_type": insight.get("announcement_type"),
                "title": insight.get("title"),
                "key_points": json.dumps(insight.get("key_points") or [], ensure_ascii=False, default=str),
                "metrics": json.dumps(insight.get("metrics") or {}, ensure_ascii=False, default=str),
                "risk_level": insight.get("risk_level"),
            },
        ).mappings().one()
    return dict(row)


def bulk_upsert_announcement_insights_pg(items: list[tuple[dict[str, Any], dict[str, Any]]]) -> int:
    if not items:
        return 0
    payload: list[dict[str, Any]] = []
    for insight, news in items:
        news_id = news.get("postgres_news_id") or news.get("news_id") or news.get("id")
        if news_id is None:
            continue
        legacy_news_id = news.get("legacy_news_id") or news.get("id")
        payload.append(
            {
                "legacy_news_id": int(legacy_news_id) if legacy_news_id is not None else None,
                "news_id": int(news_id),
                "announcement_id": insight.get("announcement_id"),
                "ts_code": insight.get("ts_code"),
                "stock_name": insight.get("stock_name"),
                "announcement_type": insight.get("announcement_type"),
                "title": insight.get("title"),
                "key_points": json.dumps(insight.get("key_points") or [], ensure_ascii=False, default=str),
                "metrics": json.dumps(insight.get("metrics") or {}, ensure_ascii=False, default=str),
                "risk_level": insight.get("risk_level"),
            }
        )
    if not payload:
        return 0
    execute(
        """
        INSERT INTO announcement_insights (
            legacy_news_id, news_id, announcement_id, ts_code, stock_name,
            announcement_type, title, key_points, metrics, risk_level,
            parsed_at, created_at, updated_at
        )
        VALUES (
            :legacy_news_id, :news_id, :announcement_id, :ts_code, :stock_name,
            :announcement_type, :title, CAST(:key_points AS jsonb),
            CAST(:metrics AS jsonb), :risk_level, now(), now(), now()
        )
        ON CONFLICT (news_id) WHERE news_id IS NOT NULL DO UPDATE SET
            legacy_news_id = EXCLUDED.legacy_news_id,
            announcement_id = EXCLUDED.announcement_id,
            ts_code = EXCLUDED.ts_code,
            stock_name = EXCLUDED.stock_name,
            announcement_type = EXCLUDED.announcement_type,
            title = EXCLUDED.title,
            key_points = EXCLUDED.key_points,
            metrics = EXCLUDED.metrics,
            risk_level = EXCLUDED.risk_level,
            parsed_at = now(),
            updated_at = now()
        """,
        payload,
    )
    return len(payload)
