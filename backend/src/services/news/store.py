"""News service internals split from src.services.news_service.

Pure move for NEWS-SPLIT-001; keep function bodies behavior-compatible.
"""
from __future__ import annotations

import hashlib
import html
import json
import logging
import re
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, fetch_val, session_scope
from src.repositories import news_event_repository
from src.services.shared.confidence_engine import (
    source_confidence as default_source_confidence,
    source_type as default_source_type,
)
from src.services.news.enrich import enrich_news_entities
from src.services.news.batch_dedup import (
    NewsBatchDedupContext,
    normalize_exact_title,
    normalize_similarity_title,
    prepare_batch_context,
    title_similarity,
)
from src.services.news.models import NEWS_TYPE_BY_SOURCE, SOURCE_CREDIBILITY, NewsItem

logger = logging.getLogger(__name__)

# ============================================================================
# 入库 / 去重
# ============================================================================


def _url_hash(url: str | None, title: str) -> str:
    return hashlib.sha256((url or title).encode("utf-8")).hexdigest()


def _content_hash(item: NewsItem) -> str:
    raw = json.dumps(
        {
            "title": item.title,
            "summary": item.summary,
            "content": item.content,
            "related_ts_codes": item.related_ts_codes,
            "related_industries": item.related_industries,
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _delete_events_for_news(news_id: int) -> dict[str, int]:
    return _delete_postgres_events_for_news_best_effort(news_id)


def _delete_postgres_events_for_news_best_effort(news_id: int) -> dict[str, int]:
    try:
        from src.services.event_query_service import delete_events_for_legacy_news_pg, event_graph_ready

        if event_graph_ready():
            return delete_events_for_legacy_news_pg(news_id)
    except Exception:
        logger.warning("failed to delete legacy news events news_id=%s", news_id, exc_info=True)
    return {"events": 0, "links": 0, "entities": 0, "impacts": 0}


def _extract_events_for_news(news_id: int) -> dict[str, Any] | None:
    try:
        from src.services.event.event_extractor_service import extract_events_for_news_ids
        from src.workflows.event_driven_news_workflow import create_impacts_for_events

        extracted = extract_events_for_news_ids([news_id])
        impacts = create_impacts_for_events(extracted.get("event_ids") or [])
        return {"events": extracted, "impacts": impacts}
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


def _apply_source_defaults(item: NewsItem) -> NewsItem:
    confidence = item.source_confidence
    credibility = item.credibility_score
    if confidence is None:
        confidence = default_source_confidence(item.source)
    if credibility is None or (
        credibility == 0.6 and item.source in SOURCE_CREDIBILITY and item.source != "manual"
    ):
        credibility = confidence
    return replace(
        item,
        credibility_score=credibility,
        news_type=item.news_type or NEWS_TYPE_BY_SOURCE.get(item.source, "other"),
        source_type=item.source_type or default_source_type(item.source),
        source_confidence=confidence,
    )


def _normalize_for_similarity(text: str) -> str:
    return normalize_similarity_title(text)


def _normalize_exact_title(text: str) -> str:
    """Normalize only width/compatibility forms and whitespace for exact dedup."""
    return normalize_exact_title(text)


def _is_recent_exact_title_duplicate(title: str) -> bool:
    """Exact normalized-title gate over the indexed 72-hour recency window."""
    normalized_title = _normalize_exact_title(title)
    if not normalized_title:
        return False
    return bool(
        fetch_val(
            """
            SELECT EXISTS (
                SELECT 1
                FROM news_articles
                WHERE COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
                  AND COALESCE(published_at, created_at) > now() - INTERVAL '72 hours'
                  AND regexp_replace(
                        normalize(COALESCE(title, ''), NFKC),
                        '[[:space:]]+',
                        '',
                        'g'
                      ) = :normalized_title
            )
            """,
            {"normalized_title": normalized_title},
        )
    )


def _title_similarity(a: str, b: str) -> float:
    return title_similarity(a, b)


def prepare_news_batch_dedup(
    items: list[NewsItem],
    *,
    dedup_similarity: bool = True,
) -> NewsBatchDedupContext:
    """Load one provider batch's URL/exact matches and bounded fuzzy pool in two reads."""
    return prepare_batch_context(
        items,
        dedup_similarity=dedup_similarity,
        ready=_postgres_news_ready,
        fetch_rows=fetch_all,
        url_hash=_url_hash,
    )


def _is_similar_to_existing(title: str, threshold: float = 0.85) -> bool:
    return _is_similar_to_existing_postgres(title, threshold=threshold)


def _postgres_news_ready() -> bool:
    try:
        from src.services.news.news_relation_service import news_stock_links_ready

        return news_stock_links_ready()
    except Exception:
        return False


def _postgres_news_by_url_hash(url_hash: str) -> dict[str, Any] | None:
    # DM news/event: typed base read via repo; facade dict == legacy SELECT * row.
    return news_event_repository.news_article_by_url_hash_as_dict(url_hash)


def _postgres_news_by_id(news_id: int) -> dict[str, Any] | None:
    return news_event_repository.news_article_by_id_or_legacy_as_dict(news_id)


def _compatible_postgres_news_row(row: dict[str, Any], item: NewsItem | None = None) -> dict[str, Any]:
    out = dict(row)
    out["postgres_news_id"] = row.get("id")
    out["id"] = row.get("legacy_news_id") or row.get("id")
    if item is not None:
        out["related_ts_codes"] = item.related_ts_codes
        out["related_industries"] = item.related_industries
    return out


def _is_similar_to_existing_postgres(title: str, threshold: float = 0.85) -> bool:
    rows = fetch_all(
        """
        SELECT title
        FROM news_articles
        WHERE COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
        ORDER BY id DESC
        LIMIT 200
        """
    )
    return any(_title_similarity(title, row.get("title") or "") >= threshold for row in rows)


def _upsert_postgres_news_item(
    item: NewsItem,
    *,
    url_hash: str,
    content_hash: str,
    write_mode: str = "full",
    atomic_graph_replace: Callable[[Any, dict[str, Any], dict[str, Any]], None] | None = None,
) -> dict[str, Any] | None:
    try:
        with session_scope() as session:
            row = session.execute(
                text(
                    """
                    INSERT INTO news_articles (
                        title, summary, content, source, url, url_hash,
                        published_at, news_type, language, country, sentiment,
                        impact_level, credibility_score, source_type,
                        source_confidence, content_hash, revision,
                        source_status, sector_hint, last_changed_at, created_at, updated_at
                    )
                    VALUES (
                        :title, :summary, :content, :source, :url, :url_hash,
                        :published_at, :news_type, :language, :country, :sentiment,
                        :impact_level, :credibility_score, :source_type,
                        :source_confidence, :content_hash, 1,
                        'ACTIVE', :sector_hint, now(), now(), now()
                    )
                    ON CONFLICT (url_hash) WHERE url_hash IS NOT NULL DO UPDATE SET
                        title = EXCLUDED.title,
                        summary = EXCLUDED.summary,
                        content = EXCLUDED.content,
                        source = EXCLUDED.source,
                        url = EXCLUDED.url,
                        published_at = EXCLUDED.published_at,
                        news_type = EXCLUDED.news_type,
                        language = EXCLUDED.language,
                        country = EXCLUDED.country,
                        sentiment = EXCLUDED.sentiment,
                        impact_level = EXCLUDED.impact_level,
                        credibility_score = EXCLUDED.credibility_score,
                        source_type = EXCLUDED.source_type,
                        source_confidence = EXCLUDED.source_confidence,
                        revision = CASE
                            WHEN news_articles.content_hash IS DISTINCT FROM EXCLUDED.content_hash
                            THEN COALESCE(news_articles.revision, 1) + 1
                            ELSE COALESCE(news_articles.revision, 1)
                        END,
                        content_hash = EXCLUDED.content_hash,
                        source_status = 'ACTIVE',
                        -- A-4:sector_hint 单值首次 hint——已有值不被无 hint 的 provider 刷掉
                        sector_hint = COALESCE(news_articles.sector_hint, EXCLUDED.sector_hint),
                        unavailable_at = NULL,
                        retracted_at = NULL,
                        last_changed_at = now(),
                        updated_at = now()
                    RETURNING *
                    """
                ),
                {
                    "title": item.title,
                    "summary": item.summary,
                    "content": item.content,
                    "source": item.source,
                    "url": item.url,
                    "url_hash": url_hash,
                    "published_at": item.published_at,
                    "news_type": item.news_type,
                    "language": item.language,
                    "country": item.country,
                    "sentiment": item.sentiment,
                    "impact_level": item.impact_level,
                    "credibility_score": item.credibility_score,
                    "source_type": item.source_type,
                    "source_confidence": item.source_confidence,
                    "content_hash": content_hash,
                    "sector_hint": item.sector_hint,
                },
            ).mappings().one()
            row_dict = dict(row)
            link_row = {
                **row_dict,
                "id": row_dict.get("legacy_news_id"),
                "related_ts_codes": item.related_ts_codes,
                "related_industries": item.related_industries,
            }
            try:
                if write_mode == "light":
                    from src.services.news.news_pg_writer_service import (
                        replace_explicit_provider_links,
                        upsert_source_link_only,
                    )

                    replace_explicit_provider_links(session, news_id=int(row_dict["id"]), row=link_row)
                    upsert_source_link_only(session, news_id=int(row_dict["id"]), row=link_row)
                else:
                    from src.services.news.news_entity_linking_service import get_name_matcher
                    from src.services.news.news_pg_writer_service import (
                        refresh_article_search_vector,
                        replace_links,
                        stock_maps,
                        upsert_version_and_source,
                    )

                    symbol_to_code, code_to_name = stock_maps(session)
                    name_matcher, name_dictionary = get_name_matcher(session)  # A-1 名称通道
                    replace_links(
                        session,
                        news_id=int(row_dict["id"]),
                        row=link_row,
                        symbol_to_code=symbol_to_code,
                        code_to_name=code_to_name,
                        name_matcher=name_matcher,
                        name_dictionary=name_dictionary,
                    )
                    upsert_version_and_source(session, news_id=int(row_dict["id"]), row=link_row)
                    refresh_article_search_vector(session, int(row_dict["id"]))
            except Exception:
                if atomic_graph_replace is not None:
                    raise
                logger.warning(
                    "failed to refresh news secondary relations news_id=%s write_mode=%s",
                    row_dict.get("id"),
                    write_mode,
                    exc_info=True,
                )
            if atomic_graph_replace is not None:
                atomic_graph_replace(session, row_dict, link_row)
        return row_dict
    except Exception:
        logger.exception("failed to upsert postgres news item url_hash=%s source=%s", url_hash, item.source)
        return None


def save_news_item(
    item: NewsItem,
    *,
    dedup_similarity: bool = True,
    process_downstream: bool = True,
    write_mode: str = "full",
    dedup_context: NewsBatchDedupContext | None = None,
) -> dict[str, Any]:
    url_hash = _url_hash(item.url, item.title)
    item = _apply_source_defaults(enrich_news_entities(item))
    content_hash = _content_hash(item)
    if _postgres_news_ready():
        pg_existing = (
            dedup_context.existing_for_url(url_hash)
            if dedup_context is not None
            else _postgres_news_by_url_hash(url_hash)
        )
        if pg_existing and pg_existing.get("content_hash") == content_hash:
            news_row = _compatible_postgres_news_row(pg_existing, item)
            return {"inserted": False, "updated": False, "news": news_row, "reason": "url_hash_duplicate"}
        if not pg_existing:
            exact_duplicate = (
                dedup_context.has_exact_title(item.title)
                if dedup_context is not None
                else _is_recent_exact_title_duplicate(item.title)
            )
            if exact_duplicate:
                return {"inserted": False, "updated": False, "news": None, "reason": "title_exact_recent_duplicate"}
            if dedup_similarity:
                similar_duplicate = (
                    dedup_context.has_similar_title(item.title, threshold=0.85)
                    if dedup_context is not None
                    else _is_similar_to_existing_postgres(item.title)
                )
                if similar_duplicate:
                    return {"inserted": False, "updated": False, "news": None, "reason": "title_similarity_duplicate"}
        deleted = {"events": 0, "links": 0, "entities": 0, "impacts": 0}
        atomic_extracted: dict[str, Any] | None = None
        atomic_impacts: dict[str, Any] | None = None
        graph_replace = None
        if pg_existing:
            pg_existing_id = int(pg_existing.get("id") or 0)
            legacy_existing_id = (
                int(pg_existing["legacy_news_id"])
                if pg_existing.get("legacy_news_id") is not None
                else pg_existing_id
            )
            mapping: dict[str, Any] | None = None
            if process_downstream:
                try:
                    from src.services.event.event_extractor_service import get_mapping_snapshot

                    mapping = get_mapping_snapshot(include_proposed=True)
                except Exception:
                    logger.exception(
                        "failed to prepare atomic news event revision postgres_news_id=%s",
                        pg_existing_id,
                    )
                    return {"inserted": False, "updated": False, "news": None, "error": "pg_upsert_failed"}

            def replace_graph(session: Any, row_dict: dict[str, Any], _link_row: dict[str, Any]) -> None:
                nonlocal atomic_extracted, atomic_impacts, deleted
                from src.services.event_query.graph_lifecycle import detach_news_source_and_cleanup_orphans

                invalidated = detach_news_source_and_cleanup_orphans(
                    session,
                    postgres_news_id=pg_existing_id,
                    legacy_news_id=legacy_existing_id,
                )
                deleted = {key: int(invalidated.get(key) or 0) for key in deleted}
                if not process_downstream:
                    return
                from src.services.event.event_extractor_service import _extract_event_from_row

                news_for_extraction = _compatible_postgres_news_row(row_dict, item)
                outcome = _extract_event_from_row(
                    news_for_extraction,
                    mapping or {},
                    check_existing=False,
                    session=session,
                )
                atomic_extracted = {
                    "created": outcome.created,
                    "skipped": outcome.skipped,
                    "event_ids": list(outcome.event_ids),
                    "degraded": False,
                    "degrade_reasons": [],
                }
                from src.workflows.event_driven_news_workflow import create_impacts_for_events

                atomic_impacts = create_impacts_for_events(
                    list(outcome.event_ids),
                    session=session,
                    defer_fanout=True,
                )

            graph_replace = replace_graph
        pg_row = _upsert_postgres_news_item(
            item,
            url_hash=url_hash,
            content_hash=content_hash,
            write_mode=write_mode,
            **({"atomic_graph_replace": graph_replace} if graph_replace is not None else {}),
        )
        if pg_row is None:
            # 修复车B SF-1:upsert 吞异常返 None 不再计成 inserted/updated(假绿+批次计数虚高)——
            # 返 error 标记,sync 单列 failed 计数并汇入批次 error_summary;无行可挂,不走下游
            return {"inserted": False, "updated": False, "news": None, "error": "pg_upsert_failed"}
        if dedup_context is not None:
            dedup_context.remember_saved(url_hash=url_hash, row=pg_row, prior_row=pg_existing)
        news_row = _compatible_postgres_news_row(pg_row, item)
        announcement_insight: dict[str, Any] | None = None
        if process_downstream and news_row and news_row.get("source") == "cninfo":
            try:
                from src.services.ops.announcement_parser_service import parse_and_store_announcement

                announcement_insight = parse_and_store_announcement(news_row)
            except Exception as exc:  # noqa: BLE001
                announcement_insight = {"error": str(exc)}
        event_result: dict[str, Any] | None = None
        if process_downstream and news_row and news_row.get("id") is not None:
            if atomic_extracted is not None:
                from src.services.event_query.impacts import fanout_event_hit

                impact_result = dict(atomic_impacts or {})
                deferred_fanout = impact_result.pop("_deferred_fanout", [])
                for deferred in deferred_fanout:
                    fanout_event_hit(deferred["row"], impact_id=int(deferred["impact_id"]))
                event_result = {
                    "events": atomic_extracted,
                    "impacts": impact_result,
                }
            else:
                event_result = _extract_events_for_news(int(news_row["id"]))
            _register_raw_news_object(news_row, item=item, content_hash=content_hash)
            _register_web_snapshot_object(news_row, item=item, content_hash=content_hash)
        if pg_existing:
            return {
                "inserted": False,
                "updated": True,
                "news": news_row,
                "reason": "content_revision",
                "invalidated": deleted,
                "event_result": event_result,
                "announcement_insight": announcement_insight,
            }
        return {
            "inserted": True,
            "news": news_row,
            "event_result": event_result,
            "announcement_insight": announcement_insight,
        }

    raise RuntimeError("PostgreSQL news tables are not ready; DuckDB news fallback has been retired")


def _register_raw_news_object(news_row: dict[str, Any], *, item: NewsItem, content_hash: str) -> None:
    try:
        from src.services.news.news_dedup_service import register_news_object_ref
        from src.services.providers.object_storage_service import store_bytes

        explicit_pg_news_id = news_row.get("postgres_news_id") or news_row.get("pg_news_id")
        pg_news_id = int(explicit_pg_news_id or news_row.get("id"))
        payload = {
            "schema": "news.raw_json.v1",
            "postgres_news_id": pg_news_id,
            "legacy_news_id": news_row.get("legacy_news_id") or news_row.get("id"),
            "content_hash": content_hash,
            "item": asdict(item),
            "stored_at": datetime.now().isoformat(timespec="seconds"),
        }
        data = json.dumps(payload, ensure_ascii=False, default=str, sort_keys=True).encode("utf-8")
        asset = store_bytes(
            data,
            object_type="raw_news_json",
            filename=f"{pg_news_id}.json",
            content_type="application/json",
            retention_days=3650,
            metadata={
                "source": item.source,
                "news_type": item.news_type,
                "content_hash": content_hash,
            },
        )
        register_news_object_ref(
            news_id=pg_news_id,
            asset_id=int(asset["id"]),
            object_type="raw_json",
            object_path=str(asset["object_path"]),
            storage_backend=str(asset["storage_backend"]),
            content_hash=str(asset["content_hash"]),
            byte_size=int(asset["byte_size"]),
            metadata={
                "source": item.source,
                "content_hash": content_hash,
                "schema": "news.raw_json.v1",
            },
            assume_postgres_id=explicit_pg_news_id is not None,
        )
    except Exception:
        logger.warning(
            "failed to register raw news object news_id=%s source=%s",
            news_row.get("postgres_news_id") or news_row.get("pg_news_id") or news_row.get("id"),
            item.source,
            exc_info=True,
        )
        return


def _register_web_snapshot_object(news_row: dict[str, Any], *, item: NewsItem, content_hash: str) -> None:
    try:
        from src.services.news.news_dedup_service import register_news_object_ref
        from src.services.providers.object_storage_service import store_bytes

        explicit_pg_news_id = news_row.get("postgres_news_id") or news_row.get("pg_news_id")
        pg_news_id = int(explicit_pg_news_id or news_row.get("id"))
        html_text = _render_news_web_snapshot(news_row, item=item)
        asset = store_bytes(
            html_text.encode("utf-8"),
            object_type="web_snapshot_html",
            filename=f"{pg_news_id}.html",
            content_type="text/html; charset=utf-8",
            retention_days=3650,
            metadata={
                "source": item.source,
                "news_type": item.news_type,
                "url": item.url,
                "content_hash": content_hash,
            },
        )
        register_news_object_ref(
            news_id=pg_news_id,
            asset_id=int(asset["id"]),
            object_type="web_snapshot",
            object_path=str(asset["object_path"]),
            storage_backend=str(asset["storage_backend"]),
            content_hash=str(asset["content_hash"]),
            byte_size=int(asset["byte_size"]),
            metadata={
                "source": item.source,
                "url": item.url,
                "content_hash": content_hash,
                "schema": "news.web_snapshot.v1",
            },
            assume_postgres_id=explicit_pg_news_id is not None,
        )
    except Exception:
        logger.warning(
            "failed to register web snapshot object news_id=%s source=%s",
            news_row.get("postgres_news_id") or news_row.get("pg_news_id") or news_row.get("id"),
            item.source,
            exc_info=True,
        )
        return


def _render_news_web_snapshot(news_row: dict[str, Any], *, item: NewsItem) -> str:
    title = item.title or str(news_row.get("title") or "")
    summary = item.summary or str(news_row.get("summary") or "")
    content = item.content or str(news_row.get("content") or "")
    url = item.url or str(news_row.get("url") or "")
    published_at = item.published_at.isoformat(timespec="seconds") if item.published_at else ""
    generated_at = datetime.now().isoformat(timespec="seconds")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{html.escape(title)}</title>
</head>
<body>
  <article data-schema="news.web_snapshot.v1">
    <h1>{html.escape(title)}</h1>
    <dl>
      <dt>source</dt><dd>{html.escape(str(item.source or ""))}</dd>
      <dt>url</dt><dd>{html.escape(url)}</dd>
      <dt>published_at</dt><dd>{html.escape(published_at)}</dd>
      <dt>snapshot_generated_at</dt><dd>{html.escape(generated_at)}</dd>
    </dl>
    <section>
      <h2>summary</h2>
      <p>{html.escape(summary)}</p>
    </section>
    <section>
      <h2>content</h2>
      <p>{html.escape(content)}</p>
    </section>
  </article>
</body>
</html>"""


def _sync_news_to_postgres_best_effort(news_row: dict[str, Any]) -> None:
    try:
        from src.services.news.news_pg_writer_service import sync_postgres_news_row

        sync_postgres_news_row(news_row)
    except Exception:
        # PG-ready ingest writes through normalized news tables and should not be
        # blocked by secondary relation/version refresh.
        logger.warning("failed to sync normalized postgres news row news_id=%s", news_row.get("id"), exc_info=True)
        return


def mark_news_source_unavailable(news_id: int, *, reason: str | None = None) -> dict[str, Any] | None:
    from src.services.news.news_lifecycle_service import mark_postgres_news_source_unavailable

    pg_row = mark_postgres_news_source_unavailable(news_id, reason=reason)
    item = _compatible_postgres_news_row(pg_row)
    if reason:
        item["governance_reason"] = reason
    return item


def retract_news_item(news_id: int, *, reason: str | None = None) -> dict[str, Any] | None:
    from src.services.news.news_lifecycle_service import retract_postgres_news

    pg_row = retract_postgres_news(news_id, reason=reason)
    invalidated_raw = pg_row.pop("_invalidated_event_graph", {})
    invalidated = {
        key: int(invalidated_raw.get(key) or 0)
        for key in ("events", "links", "entities", "impacts")
    }
    out = _compatible_postgres_news_row(pg_row)
    out["invalidated"] = invalidated
    if reason:
        out["governance_reason"] = reason
    return out


def _is_news_referenced_by_reports(news_id: int) -> bool:
    patterns = [f"%news_id={news_id}%", f"%news:{news_id}%", f"%news_id: {news_id}%"]
    exists = fetch_val(
        # tenant-ok: news retraction guard checks global report references, returns only boolean existence.
        """
        SELECT 1
        FROM reports
        WHERE (content_markdown LIKE :p0
           OR content_markdown LIKE :p1
           OR content_markdown LIKE :p2)
          AND status <> 'RETRACTED'  -- 钉子1 同族:退役报告的引用不阻新闻退役
        LIMIT 1
        """,
        {"p0": patterns[0], "p1": patterns[1], "p2": patterns[2]},
    )
    return bool(exists)


def purge_old_news(
    *,
    retention_days: int = 365,
    preserve_report_references: bool = True,
    source: str | None = None,
) -> dict[str, Any]:
    cutoff = datetime.now() - timedelta(days=retention_days)
    params: dict[str, Any] = {"cutoff": cutoff}
    where = ["COALESCE(published_at, created_at) < :cutoff"]
    if source:
        where.append("source = :source")
        params["source"] = source
    deleted = 0
    preserved: list[int] = []
    with session_scope() as session:
        rows = session.execute(
            text(
                f"""
                SELECT id, legacy_news_id
                FROM news_articles
                WHERE {" AND ".join(where)}
                ORDER BY id
                """
            ),
            params,
        ).mappings().all()
        for row in rows:
            pg_id = int(row["id"])
            legacy_id = int(row["legacy_news_id"]) if row.get("legacy_news_id") is not None else None
            report_ids = [pg_id] + ([legacy_id] if legacy_id is not None else [])
            if preserve_report_references and any(_is_news_referenced_by_reports(rid) for rid in report_ids):
                preserved.append(legacy_id or pg_id)
                continue
            try:
                from src.services.event_query_service import delete_events_for_postgres_news_pg

                delete_events_for_postgres_news_pg(postgres_news_id=pg_id, legacy_news_id=legacy_id)
            except Exception:
                logger.warning(
                    "failed to delete events before purging old news postgres_news_id=%s legacy_news_id=%s",
                    pg_id,
                    legacy_id,
                    exc_info=True,
                )
            session.execute(text("DELETE FROM announcement_insights WHERE news_id = :news_id"), {"news_id": pg_id})
            session.execute(text("DELETE FROM news_articles WHERE id = :news_id"), {"news_id": pg_id})
            deleted += 1
    return {
        "retention_days": retention_days,
        "cutoff": cutoff,
        "deleted": deleted,
        "preserved_report_references": preserved,
    }




__all__ = [
    "_url_hash",
    "_content_hash",
    "_delete_events_for_news",
    "_delete_postgres_events_for_news_best_effort",
    "_extract_events_for_news",
    "_apply_source_defaults",
    "_normalize_exact_title",
    "_is_recent_exact_title_duplicate",
    "_normalize_for_similarity",
    "_title_similarity",
    "_is_similar_to_existing",
    "_postgres_news_ready",
    "_postgres_news_by_url_hash",
    "_postgres_news_by_id",
    "_compatible_postgres_news_row",
    "_is_similar_to_existing_postgres",
    "prepare_news_batch_dedup",
    "_upsert_postgres_news_item",
    "save_news_item",
    "_register_raw_news_object",
    "_register_web_snapshot_object",
    "_render_news_web_snapshot",
    "_sync_news_to_postgres_best_effort",
    "mark_news_source_unavailable",
    "retract_news_item",
    "_is_news_referenced_by_reports",
    "purge_old_news",
]
