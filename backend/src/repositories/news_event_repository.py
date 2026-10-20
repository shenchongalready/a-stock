"""Typed read-only repository for the news / event subdomain (DOMAIN-MODEL-001).

Base-table reads for ``news_articles`` / ``event_records`` / ``event_stock_impacts``
/ ``event_entities`` / ``news_theme_tags`` return typed entities
(``src.domain.news_event``); each has a thin ``*_as_dict(s)`` facade returning the
legacy column-keyed dict shape.

Read-only. The ``news_articles`` full-row readers replicate, byte-for-byte, the
existing ``SELECT * FROM news_articles WHERE ...`` reads in ``news/store.py`` so
behaviour is unchanged. Narrow-projection / join / aggregate consumer reads are
intentionally NOT funnelled through full-entity ``to_dict`` (that would change the
dict shape or pull large columns like ``content`` / ``search_vector``); those stay
as-is — see the DOMAIN-MODEL execution record for the deferral list. Writes /
ingestion are out of scope.
"""

from __future__ import annotations

from typing import Any

from src.domain.news_event import (
    EventEntity,
    EventNarrative,
    EventRecord,
    EventStockImpact,
    NewsArticle,
    NewsThemeTag,
)
from src.infrastructure.postgres import fetch_all, fetch_one


# ---- news_articles -------------------------------------------------------

def news_article_by_url_hash(url_hash: str) -> NewsArticle | None:
    row = fetch_one(
        "SELECT * FROM news_articles WHERE url_hash = :url_hash LIMIT 1",
        {"url_hash": url_hash},
    )
    return NewsArticle.from_row(row) if row else None


def news_article_by_id_or_legacy(news_id: int) -> NewsArticle | None:
    row = fetch_one(
        "SELECT * FROM news_articles WHERE id = :news_id OR legacy_news_id = :news_id LIMIT 1",
        {"news_id": news_id},
    )
    return NewsArticle.from_row(row) if row else None


def news_articles_by_ids(news_ids: list[int]) -> list[NewsArticle]:
    if not news_ids:
        return []
    rows = fetch_all(
        "SELECT * FROM news_articles WHERE id = ANY(:news_ids) ORDER BY id",
        {"news_ids": list(news_ids)},
    )
    return [NewsArticle.from_row(row) for row in rows]


def recent_active_news(limit: int) -> list[NewsArticle]:
    """Most recent non-retracted articles (matches news_theme_service candidates read)."""
    rows = fetch_all(
        """
        SELECT * FROM news_articles
        WHERE COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
        ORDER BY COALESCE(published_at, created_at) DESC, id DESC
        LIMIT :limit
        """,
        {"limit": int(limit)},
    )
    return [NewsArticle.from_row(row) for row in rows]


# ---- event_records -------------------------------------------------------

def event_record_by_id(event_id: str) -> EventRecord | None:
    row = fetch_one("SELECT * FROM event_records WHERE event_id = :event_id LIMIT 1", {"event_id": event_id})
    return EventRecord.from_row(row) if row else None


# ---- event_stock_impacts -------------------------------------------------

def impacts_for_event(event_id: str) -> list[EventStockImpact]:
    rows = fetch_all(
        "SELECT * FROM event_stock_impacts WHERE event_id = :event_id ORDER BY id",
        {"event_id": event_id},
    )
    return [EventStockImpact.from_row(row) for row in rows]


def impacts_for_ts_code(ts_code: str) -> list[EventStockImpact]:
    rows = fetch_all(
        "SELECT * FROM event_stock_impacts WHERE ts_code = :ts_code ORDER BY id",
        {"ts_code": ts_code.upper()},
    )
    return [EventStockImpact.from_row(row) for row in rows]


# ---- event_entities ------------------------------------------------------

def entities_for_event(event_id: str) -> list[EventEntity]:
    rows = fetch_all(
        "SELECT * FROM event_entities WHERE event_id = :event_id ORDER BY id",
        {"event_id": event_id},
    )
    return [EventEntity.from_row(row) for row in rows]


# ---- news_theme_tags -----------------------------------------------------

def theme_tags_for_news(news_id: int) -> list[NewsThemeTag]:
    rows = fetch_all(
        "SELECT * FROM news_theme_tags WHERE news_id = :news_id ORDER BY id",
        {"news_id": news_id},
    )
    return [NewsThemeTag.from_row(row) for row in rows]


# ---- thin dict facades (legacy shape for un-migrated consumers) ----------

def news_article_by_url_hash_as_dict(url_hash: str) -> dict[str, Any] | None:
    article = news_article_by_url_hash(url_hash)
    return article.to_dict() if article else None


def news_article_by_id_or_legacy_as_dict(news_id: int) -> dict[str, Any] | None:
    article = news_article_by_id_or_legacy(news_id)
    return article.to_dict() if article else None


def recent_active_news_as_dicts(limit: int) -> list[dict[str, Any]]:
    return [article.to_dict() for article in recent_active_news(limit)]


# ---- event_narratives ----------------------------------------------------

def event_narrative_by_id(narrative_id: int) -> EventNarrative | None:
    row = fetch_one("SELECT * FROM event_narratives WHERE id = :nid LIMIT 1", {"nid": narrative_id})
    return EventNarrative.from_row(row) if row else None


