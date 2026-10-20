"""DOMAIN-MODEL-001 · news/event typed entities + repo facade + wiring.

Pure unit tests (no DB): from_row/to_dict boundary, type preservation, schema
drift guard, repo typed reads + facade, and store wiring equivalence.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import datetime
from decimal import Decimal

import pytest

from src.domain.news_event import (
    EventEntity,
    EventNarrative,
    EventRecord,
    EventStockImpact,
    NewsArticle,
    NewsThemeTag,
)
from src.repositories import news_event_repository

pytestmark = pytest.mark.unit


NEWS_ARTICLE_ROW = {
    "id": 1, "legacy_news_id": None, "title": "英伟达发布新芯片", "summary": "摘要", "content": "正文",
    "source": "reuters", "url": "https://x/y", "url_hash": "abc123", "published_at": datetime(2026, 6, 18, 9, 0),
    "news_type": "company", "language": "en", "country": "US", "raw_object_path": None,
    "created_at": datetime(2026, 6, 18, 9, 5), "updated_at": datetime(2026, 6, 18, 9, 5),
    "sentiment": "positive", "impact_level": "high", "credibility_score": Decimal("0.900"),
    "source_type": "wire", "source_confidence": Decimal("0.950"), "content_hash": "h1", "revision": 1,
    "source_status": "ACTIVE", "unavailable_at": None, "retracted_at": None, "last_changed_at": None,
    "search_vector": "'chip':3 'nvidia':1", "title_cn": "英伟达发布新芯片", "title_translated_by": "LLM",
}

EVENT_RECORD_ROW = {
    "event_id": "EVT-1", "legacy_event_id": None, "event_title": "标题", "event_summary": "摘要",
    "event_type": "policy", "polarity": "positive", "event_time": datetime(2026, 6, 18, 8, 0),
    "final_confidence": Decimal("0.880"), "metadata": {"source": "x"}, "created_at": datetime(2026, 6, 18, 8, 1),
    "updated_at": datetime(2026, 6, 18, 8, 1), "event_level": "national", "event_region": "CN",
    "event_confidence": Decimal("0.800"), "affected_industries": ["半导体"], "affected_topics": ["AI"],
    "confidence_breakdown": {"a": 0.5},
}

EVENT_STOCK_IMPACT_ROW = {
    "id": 5, "event_id": "EVT-1", "ts_code": "600519.SH", "stock_name": "贵州茅台",
    "impact_direction": "positive", "impact_level": "high", "impact_path": "链路",
    "mapping_confidence": Decimal("0.700"), "final_confidence": Decimal("0.750"),
    "market_validation": {"t1": 0.01}, "reasoning": "理由", "risks": "风险", "metadata": {"k": "v"},
    "created_at": datetime(2026, 6, 18, 8, 2), "updated_at": datetime(2026, 6, 18, 8, 2),
}

EVENT_ENTITY_ROW = {
    "id": 9, "event_id": "EVT-1", "entity_id": "ENT-1", "role": "subject",
    "confidence": Decimal("0.900"), "metadata": {"src": "extractor"}, "created_at": datetime(2026, 6, 18, 8, 3),
}

NEWS_THEME_TAG_ROW = {
    "id": 3, "news_id": 1, "theme_id": 7, "confidence": Decimal("0.900"), "tagged_by": "RULE",
    "evidence": "keyword", "audit_id": "RULE:x", "created_at": datetime(2026, 6, 18, 9, 6),
}

EVENT_NARRATIVE_ROW = {
    "id": 4, "slug": "ai-chip-2026", "name": "AI 芯片叙事", "summary": "摘要", "category": "算力",
    "time_start": datetime(2026, 6, 1, 0, 0), "time_end": datetime(2026, 6, 18, 0, 0),
    "impact_level": "high", "confidence": Decimal("0.880"), "member_event_ids": ["EVT-1", "EVT-2"],
    "tagged_by": "RULE", "audit_id": "RULE:n", "status": "ACTIVE",
    "created_at": datetime(2026, 6, 18, 8, 0), "updated_at": datetime(2026, 6, 18, 8, 0),
}

CASES = [
    (NewsArticle, NEWS_ARTICLE_ROW),
    (EventRecord, EVENT_RECORD_ROW),
    (EventStockImpact, EVENT_STOCK_IMPACT_ROW),
    (EventEntity, EVENT_ENTITY_ROW),
    (NewsThemeTag, NEWS_THEME_TAG_ROW),
    (EventNarrative, EVENT_NARRATIVE_ROW),
]


@pytest.mark.parametrize("entity_cls, row", CASES)
def test_round_trip(entity_cls, row) -> None:
    assert entity_cls.from_row(row).to_dict() == {c: row[c] for c in entity_cls._COLUMNS}


@pytest.mark.parametrize("entity_cls, row", CASES)
def test_from_row_ignores_enriched_keys(entity_cls, row) -> None:
    enriched = {**row, "account_name": "x", "rank": 1, "joined_col": "y"}
    assert entity_cls.from_row(enriched).to_dict() == entity_cls.from_row(row).to_dict()


@pytest.mark.parametrize("entity_cls, row", CASES)
def test_type_preserved(entity_cls, row) -> None:
    out = entity_cls.from_row(row).to_dict()
    for column, value in row.items():
        if value is not None:
            assert type(out[column]) is type(value), column


def test_jsonb_and_decimal_not_coerced() -> None:
    rec = EventRecord.from_row(EVENT_RECORD_ROW).to_dict()
    assert isinstance(rec["metadata"], dict) and isinstance(rec["affected_industries"], list)
    assert isinstance(rec["final_confidence"], Decimal)


def test_columns_match_documented_counts() -> None:
    expected = {NewsArticle: 29, EventRecord: 17, EventStockImpact: 15, EventEntity: 7, NewsThemeTag: 8, EventNarrative: 15}
    for entity_cls, n in expected.items():
        assert len(entity_cls._COLUMNS) == n
        assert tuple(f.name for f in fields(entity_cls)) == entity_cls._COLUMNS


def test_repo_typed_reads_and_facade(monkeypatch) -> None:
    monkeypatch.setattr(news_event_repository, "fetch_one", lambda sql, params=None: dict(NEWS_ARTICLE_ROW))
    monkeypatch.setattr(news_event_repository, "fetch_all", lambda sql, params=None: [dict(NEWS_ARTICLE_ROW)])

    art = news_event_repository.news_article_by_url_hash("abc123")
    assert isinstance(art, NewsArticle)
    assert news_event_repository.news_article_by_url_hash_as_dict("abc123") == NewsArticle.from_row(NEWS_ARTICLE_ROW).to_dict()
    assert news_event_repository.recent_active_news_as_dicts(5) == [NewsArticle.from_row(NEWS_ARTICLE_ROW).to_dict()]


def test_repo_none_when_absent(monkeypatch) -> None:
    monkeypatch.setattr(news_event_repository, "fetch_one", lambda sql, params=None: None)
    assert news_event_repository.news_article_by_url_hash("nope") is None
    assert news_event_repository.news_article_by_url_hash_as_dict("nope") is None


def test_store_wiring_returns_facade_dict(monkeypatch) -> None:
    from src.services.news import store

    monkeypatch.setattr(
        store.news_event_repository, "news_article_by_url_hash_as_dict",
        lambda h: NewsArticle.from_row(NEWS_ARTICLE_ROW).to_dict(),
    )
    out = store._postgres_news_by_url_hash("abc123")
    assert out == NewsArticle.from_row(NEWS_ARTICLE_ROW).to_dict()
    assert set(out) == set(NewsArticle._COLUMNS)  # full base row, no shape change
