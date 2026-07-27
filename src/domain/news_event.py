"""Typed read-model entities for the news / event subdomain (DOMAIN-MODEL-001).

Core read tables: ``news_articles`` / ``event_records`` / ``event_stock_impacts``
/ ``event_entities`` / ``news_theme_tags``. Fields mirror the current DB schema
exactly (introspected from ``information_schema`` — including index/jsonb columns
such as ``news_articles.search_vector``).

Same boundary contract as the account-ledger / market-quote pilots:
``from_row`` reads only the entity's own ``_COLUMNS`` (ignoring join/aggregate
enrichment keys), ``to_dict`` re-emits exactly those columns with DB-native
value types preserved (``Decimal`` / ``date`` / ``datetime`` / jsonb ``dict``|
``list`` / tsvector ``str``), and an import-time guard keeps ``_COLUMNS`` in sync
with the dataclass fields. Frozen dataclasses, no per-field coercion.

Read-only entities — writes / ingestion live elsewhere and are out of scope.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar, Mapping, TypeVar

T = TypeVar("T", bound="_Row")


class _Row:
    """Shared from_row/to_dict boundary for news/event entities."""

    __slots__ = ()
    _COLUMNS: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def from_row(cls: type[T], row: Mapping[str, Any]) -> T:
        return cls(**{column: row.get(column) for column in cls._COLUMNS})  # type: ignore[call-arg]

    def to_dict(self) -> dict[str, Any]:
        return {column: getattr(self, column) for column in self._COLUMNS}


@dataclass(frozen=True, slots=True)
class NewsArticle(_Row):
    """A row of ``news_articles``."""

    id: int
    legacy_news_id: int | None
    title: str
    summary: str | None
    content: str | None
    source: str
    url: str | None
    url_hash: str | None
    published_at: datetime | None
    news_type: str | None
    language: str | None
    country: str | None
    raw_object_path: str | None
    created_at: datetime
    updated_at: datetime
    sentiment: str | None
    impact_level: str | None
    credibility_score: Decimal | None
    source_type: str | None
    source_confidence: Decimal | None
    content_hash: str | None
    revision: int
    source_status: str
    unavailable_at: datetime | None
    retracted_at: datetime | None
    last_changed_at: datetime | None
    search_vector: Any
    title_cn: str | None
    title_translated_by: str | None

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id", "legacy_news_id", "title", "summary", "content", "source", "url", "url_hash",
        "published_at", "news_type", "language", "country", "raw_object_path", "created_at",
        "updated_at", "sentiment", "impact_level", "credibility_score", "source_type",
        "source_confidence", "content_hash", "revision", "source_status", "unavailable_at",
        "retracted_at", "last_changed_at", "search_vector", "title_cn", "title_translated_by",
    )


@dataclass(frozen=True, slots=True)
class EventRecord(_Row):
    """A row of ``event_records``."""

    event_id: str
    legacy_event_id: str | None
    event_title: str
    event_summary: str | None
    event_type: str
    polarity: str | None
    event_time: datetime | None
    final_confidence: Decimal | None
    metadata: Any
    created_at: datetime
    updated_at: datetime
    event_level: str | None
    event_region: str | None
    event_confidence: Decimal | None
    affected_industries: Any
    affected_topics: Any
    confidence_breakdown: Any

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "event_id", "legacy_event_id", "event_title", "event_summary", "event_type", "polarity",
        "event_time", "final_confidence", "metadata", "created_at", "updated_at", "event_level",
        "event_region", "event_confidence", "affected_industries", "affected_topics",
        "confidence_breakdown",
    )


@dataclass(frozen=True, slots=True)
class EventStockImpact(_Row):
    """A row of ``event_stock_impacts``."""

    id: int
    event_id: str
    ts_code: str
    stock_name: str | None
    impact_direction: str | None
    impact_level: str | None
    impact_path: str | None
    mapping_confidence: Decimal | None
    final_confidence: Decimal | None
    market_validation: Any
    reasoning: str | None
    risks: str | None
    metadata: Any
    created_at: datetime
    updated_at: datetime

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id", "event_id", "ts_code", "stock_name", "impact_direction", "impact_level",
        "impact_path", "mapping_confidence", "final_confidence", "market_validation", "reasoning",
        "risks", "metadata", "created_at", "updated_at",
    )


@dataclass(frozen=True, slots=True)
class EventEntity(_Row):
    """A row of ``event_entities``."""

    id: int
    event_id: str
    entity_id: str
    role: str | None
    confidence: Decimal | None
    metadata: Any
    created_at: datetime

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id", "event_id", "entity_id", "role", "confidence", "metadata", "created_at",
    )


@dataclass(frozen=True, slots=True)
class NewsThemeTag(_Row):
    """A row of ``news_theme_tags``."""

    id: int
    news_id: int | None
    theme_id: int
    confidence: Decimal | None
    tagged_by: str
    evidence: str | None
    audit_id: str | None
    created_at: datetime

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id", "news_id", "theme_id", "confidence", "tagged_by", "evidence", "audit_id", "created_at",
    )


@dataclass(frozen=True, slots=True)
class EventNarrative(_Row):
    """A row of ``event_narratives`` (rule-aggregated event-chain snapshot)."""

    id: int
    slug: str
    name: str
    summary: str | None
    category: str | None
    time_start: datetime | None
    time_end: datetime | None
    impact_level: str | None
    confidence: Decimal | None
    member_event_ids: Any
    tagged_by: str
    audit_id: str | None
    status: str
    created_at: datetime
    updated_at: datetime

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id", "slug", "name", "summary", "category", "time_start", "time_end", "impact_level",
        "confidence", "member_event_ids", "tagged_by", "audit_id", "status", "created_at",
        "updated_at",
    )


def _assert_columns_match_fields() -> None:
    for entity in (NewsArticle, EventRecord, EventStockImpact, EventEntity, NewsThemeTag, EventNarrative):
        field_names = tuple(f.name for f in fields(entity))
        if field_names != entity._COLUMNS:
            raise AssertionError(
                f"{entity.__name__}: _COLUMNS {entity._COLUMNS} != dataclass fields {field_names}"
            )


_assert_columns_match_fields()
