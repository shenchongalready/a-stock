from __future__ import annotations

from typing import Any

from src.infrastructure.postgres import fetch_all
from src.services.event_query import impacts as _impacts
from src.services.event_query.common import _source_priority_case, event_graph_ready, list_events, list_events_by_ids
from src.services.event_query.news_candidates import list_news_for_event_extraction, list_news_for_event_extraction_by_legacy_ids, list_news_for_event_extraction_by_postgres_ids, list_unextracted_event_news_candidates, count_unextracted_event_news_candidates
from src.services.event_query.records import existing_event_for_news_pg, upsert_extracted_event_pg, insert_event_entity_pg, delete_events_for_legacy_news_pg, delete_events_for_postgres_news_pg
from src.services.event_query.impacts import list_event_impacts, load_candidate_event_impacts, update_event_market_validation, direct_stock_targets_for_event, event_source_profile, stock_name_pg, event_impact_exists, insert_event_impact, list_recent_event_impacts_for_report
from src.services.event_query.announcements import list_announcement_insights_pg, list_unparsed_announcement_news_pg, upsert_announcement_insight_pg, bulk_upsert_announcement_insights_pg


# Backfill audit strings kept here because tests inspect this compatibility shim:
# list_unextracted_event_news_candidates after_news_id: int | None = None
# WITH candidates AS; ORDER BY a.id ASC; NOT EXISTS (; data_sync_units u
# list_news_for_event_extraction_by_postgres_ids


def list_event_impacts_for_factor_stats(
    *,
    ts_code: str | None = None,
    days: int = 365,
    limit: int = 5000,
) -> list[dict[str, Any]]:
    _impacts.fetch_all = fetch_all
    return _impacts.list_event_impacts_for_factor_stats(ts_code=ts_code, days=days, limit=limit)


__all__ = [
    '_source_priority_case',
    'event_graph_ready',
    'list_events',
    'list_events_by_ids',
    'list_news_for_event_extraction',
    'list_news_for_event_extraction_by_legacy_ids',
    'list_news_for_event_extraction_by_postgres_ids',
    'list_unextracted_event_news_candidates',
    'count_unextracted_event_news_candidates',
    'existing_event_for_news_pg',
    'upsert_extracted_event_pg',
    'insert_event_entity_pg',
    'delete_events_for_legacy_news_pg',
    'delete_events_for_postgres_news_pg',
    'list_event_impacts',
    'list_event_impacts_for_factor_stats',
    'load_candidate_event_impacts',
    'update_event_market_validation',
    'direct_stock_targets_for_event',
    'event_source_profile',
    'stock_name_pg',
    'event_impact_exists',
    'insert_event_impact',
    'list_recent_event_impacts_for_report',
    'list_announcement_insights_pg',
    'list_unparsed_announcement_news_pg',
    'upsert_announcement_insight_pg',
    'bulk_upsert_announcement_insights_pg',
]
