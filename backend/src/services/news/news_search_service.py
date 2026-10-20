from __future__ import annotations

import base64
import json
import math
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from src.services.news.search_vector_sql import search_vector_expr
from src.infrastructure.postgres import fetch_all, fetch_one_returning, session_scope


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _encode_cursor(published_at: Any, news_id: Any) -> str:
    payload = {
        "published_at": published_at.isoformat() if hasattr(published_at, "isoformat") else str(published_at or ""),
        "id": int(news_id),
    }
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str | None) -> dict[str, Any] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii") + b"===")
        payload = json.loads(raw.decode("utf-8"))
        return {"published_at": payload["published_at"], "id": int(payload["id"])}
    except Exception as exc:
        raise ValueError("invalid news cursor") from exc


_QUERY_CURSOR_VERSION = 1
_QUERY_ARM_LIMIT = 5_000
_QUERY_CURSOR_SCORE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _finite_query_score(value: Any) -> str:
    score = str(value)
    if len(score) > 64 or not _QUERY_CURSOR_SCORE.fullmatch(score):
        raise ValueError("invalid news cursor")
    try:
        parsed = float(score)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid news cursor") from exc
    if not math.isfinite(parsed):
        raise ValueError("invalid news cursor")
    return score


def _query_cursor_event_time(value: Any) -> str:
    encoded = value.isoformat() if hasattr(value, "isoformat") else str(value or "")
    if not encoded or len(encoded) > 64:
        raise ValueError("invalid news cursor")
    try:
        parsed = datetime.fromisoformat(encoded.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("invalid news cursor") from exc
    if parsed.tzinfo is None:
        raise ValueError("invalid news cursor")
    return encoded


def _finite_double_sql(expression: str) -> str:
    return f"""
        CAST(
            CASE
                WHEN ({expression}) IS NULL
                  OR LOWER(CAST(({expression}) AS text)) IN ('nan', 'infinity', '-infinity')
                THEN 0.0::double precision
                ELSE CAST(({expression}) AS double precision)
            END
            AS double precision
        )
    """


def _encode_query_cursor(
    *,
    query: str,
    ranking_score: Any,
    event_time: Any,
    news_id: Any,
) -> str:
    payload = {
        "v": _QUERY_CURSOR_VERSION,
        "query": query,
        "ranking_score": _finite_query_score(ranking_score),
        "event_time": _query_cursor_event_time(event_time),
        "id": int(news_id),
    }
    return base64.urlsafe_b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii")


def _decode_query_cursor(cursor: str | None, *, query: str) -> dict[str, Any] | None:
    if not cursor:
        return None
    try:
        if len(cursor) > 2048 or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", cursor) or len(cursor) % 4 == 1:
            raise ValueError("invalid query cursor encoding")
        raw = base64.b64decode(
            cursor.encode("ascii") + b"=" * (-len(cursor) % 4),
            altchars=b"-_",
            validate=True,
        )
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or set(payload) != {"v", "query", "ranking_score", "event_time", "id"}:
            raise ValueError("invalid query cursor payload")
        if type(payload.get("v")) is not int or payload.get("v") != _QUERY_CURSOR_VERSION:
            raise ValueError("invalid query cursor version")
        if not isinstance(payload.get("query"), str) or payload.get("query") != query:
            raise ValueError("query cursor scope mismatch")
        if not isinstance(payload["ranking_score"], str):
            raise ValueError("invalid query cursor score")
        if isinstance(payload["id"], bool) or not isinstance(payload["id"], int) or payload["id"] <= 0:
            raise ValueError("invalid query cursor id")
        return {
            "ranking_score": _finite_query_score(payload["ranking_score"]),
            "event_time": _query_cursor_event_time(payload["event_time"]),
            "id": payload["id"],
        }
    except Exception as exc:
        raise ValueError("invalid news cursor") from exc


def refresh_news_search_vectors(*, limit: int | None = None) -> dict[str, Any]:
    limit_clause = "LIMIT :limit" if limit is not None else ""
    params = {"limit": limit} if limit is not None else {}
    rows = fetch_all(
        f"""
        WITH target AS (
            SELECT id
            FROM news_articles
            WHERE search_vector IS NULL
            ORDER BY id
            {limit_clause}
        )
                -- 写口意图[news_articles:search-vector-backfill]·IS NULL 补建·时钟:bump updated_at
        UPDATE news_articles a
        SET search_vector =
            {search_vector_expr("a")},
            updated_at = now()
        FROM target
        WHERE a.id = target.id
        RETURNING a.id
        """,
        params,
    )
    return {"updated": len(rows)}


def search_news_articles(
    *,
    user_id: int | None = None,
    query: str | None = None,
    ts_code: str | None = None,
    source: str | None = None,
    sentiment: str | None = None,
    impact_level: str | None = None,
    news_type: str | None = None,
    include_hidden: bool = False,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    normalized_query = (query or "").strip()
    decoded_cursor = (
        _decode_query_cursor(cursor, query=normalized_query)
        if normalized_query
        else _decode_cursor(cursor)
    )
    normalized_ts_code = ts_code.strip().upper() if ts_code else None
    limit = max(1, min(int(limit), 100))

    where = ["COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'"]
    params: dict[str, Any] = {
        "user_id": user_id,
        "query": normalized_query,
        "limit": limit + 1,
    }
    if normalized_ts_code:
        where.append(
            "EXISTS (SELECT 1 FROM news_stock_links filtered_link "
            "WHERE filtered_link.news_id = a.id AND filtered_link.ts_code = :ts_code)"
        )
        params["ts_code"] = normalized_ts_code
    if source:
        where.append("a.source = :source")
        params["source"] = source
    if sentiment:
        where.append("a.sentiment = :sentiment")
        params["sentiment"] = sentiment
    if impact_level:
        where.append("a.impact_level = :impact_level")
        params["impact_level"] = impact_level
    if news_type:
        where.append("a.news_type = :news_type")
        params["news_type"] = news_type
    if not include_hidden and user_id is not None:
        where.append("COALESCE(s.hidden, false) IS NOT TRUE")
    if decoded_cursor and not normalized_query:
        where.append(
            """
            (
                COALESCE(a.published_at, a.created_at) < CAST(:cursor_published_at AS timestamptz)
                OR (
                    COALESCE(a.published_at, a.created_at) = CAST(:cursor_published_at AS timestamptz)
                    AND a.id < :cursor_id
                )
            )
            """
        )
        params["cursor_published_at"] = decoded_cursor["published_at"]
        params["cursor_id"] = decoded_cursor["id"]

    if normalized_query:
        text_rank_sql = _finite_double_sql("ts_rank_cd(a.search_vector, plainto_tsquery('simple', :query))")
        title_similarity_sql = _finite_double_sql("similarity(a.title, :query)")
        summary_similarity_sql = _finite_double_sql("similarity(COALESCE(a.summary, ''), :query)")
        title_hit_sql = "CASE WHEN a.title ILIKE '%' || :query || '%' THEN 1 ELSE 0 END"
        summary_hit_sql = "CASE WHEN COALESCE(a.summary, '') ILIKE '%' || :query || '%' THEN 1 ELSE 0 END"
    else:
        text_rank_sql = "0"
        title_similarity_sql = "0"
        summary_similarity_sql = "0"
        title_hit_sql = "0"
        summary_hit_sql = "0"
    score_sql = f"""
        ({text_rank_sql}) * 1.00
        + ({title_similarity_sql}) * 0.70
        + ({summary_similarity_sql}) * 0.25
        + ({title_hit_sql}) * 0.60
        + ({summary_hit_sql}) * 0.20
    """
    if normalized_query:
        score_sql = _finite_double_sql(score_sql)
    ranking_score_sql = f"""
        ({score_sql})
        + COALESCE(link_stats.max_confidence, 0) * 0.20
        + COALESCE(a.credibility_score, 0) * 0.10
    """
    if normalized_query:
        ranking_score_sql = _finite_double_sql(ranking_score_sql)

    candidate_source_sql = "FROM news_articles a"
    candidate_link_join_sql = """LEFT JOIN LATERAL (
            SELECT MAX(link.confidence) AS max_confidence
            FROM news_stock_links link
            WHERE link.news_id = a.id
        ) link_stats ON TRUE"""
    indexed_candidate_ctes = ""
    if normalized_query:
        params["candidate_limit"] = _QUERY_ARM_LIMIT
        arm_where = ["COALESCE(candidate.source_status, 'ACTIVE') <> 'RETRACTED'"]
        if normalized_ts_code:
            arm_where.append(
                "EXISTS (SELECT 1 FROM news_stock_links filtered_link "
                "WHERE filtered_link.news_id = candidate.id AND filtered_link.ts_code = :ts_code)"
            )
        if source:
            arm_where.append("candidate.source = :source")
        if sentiment:
            arm_where.append("candidate.sentiment = :sentiment")
        if impact_level:
            arm_where.append("candidate.impact_level = :impact_level")
        if news_type:
            arm_where.append("candidate.news_type = :news_type")
        arm_state_join = ""
        if not include_hidden and user_id is not None:
            arm_state_join = """
                LEFT JOIN user_news_states candidate_state
                  ON candidate_state.news_id = candidate.id
                 AND candidate_state.user_id = :user_id
            """
            arm_where.append("COALESCE(candidate_state.hidden, false) IS NOT TRUE")
        arm_predicates = " AND ".join(arm_where)

        # Each indexable arm applies the complete public filter before its stable
        # 5k cap.  The union is therefore bounded at 20k before exact reranking.
        indexed_candidate_ctes = f"""
            trigram_threshold AS MATERIALIZED (
                SELECT set_config('pg_trgm.similarity_threshold', '0.08', true) AS applied
            ),
            fts_candidates AS MATERIALIZED (
                SELECT candidate.id
                FROM news_articles candidate
                {arm_state_join}
                WHERE {arm_predicates}
                  AND candidate.search_vector @@ plainto_tsquery('simple', :query)
                ORDER BY
                    ts_rank_cd(candidate.search_vector, plainto_tsquery('simple', :query)) DESC,
                    COALESCE(candidate.published_at, candidate.created_at) DESC,
                    candidate.id DESC
                LIMIT :candidate_limit
            ),
            title_candidates AS MATERIALIZED (
                SELECT candidate.id
                FROM news_articles candidate
                {arm_state_join}
                WHERE {arm_predicates}
                  AND candidate.title ILIKE '%' || :query || '%'
                ORDER BY
                    similarity(candidate.title, :query) DESC,
                    COALESCE(candidate.published_at, candidate.created_at) DESC,
                    candidate.id DESC
                LIMIT :candidate_limit
            ),
            summary_candidates AS MATERIALIZED (
                SELECT candidate.id
                FROM news_articles candidate
                {arm_state_join}
                WHERE {arm_predicates}
                  AND candidate.summary ILIKE '%' || :query || '%'
                ORDER BY
                    similarity(COALESCE(candidate.summary, ''), :query) DESC,
                    COALESCE(candidate.published_at, candidate.created_at) DESC,
                    candidate.id DESC
                LIMIT :candidate_limit
            ),
            similarity_candidates AS MATERIALIZED (
                SELECT candidate.id
                FROM news_articles candidate
                CROSS JOIN trigram_threshold threshold
                {arm_state_join}
                WHERE {arm_predicates}
                  AND threshold.applied IS NOT NULL
                  AND candidate.title % :query
                  AND similarity(candidate.title, :query) > 0.08
                ORDER BY
                    similarity(candidate.title, :query) DESC,
                    COALESCE(candidate.published_at, candidate.created_at) DESC,
                    candidate.id DESC
                LIMIT :candidate_limit
            ),
            search_candidates AS MATERIALIZED (
                SELECT id FROM fts_candidates
                UNION
                SELECT id FROM title_candidates
                UNION
                SELECT id FROM summary_candidates
                UNION
                SELECT id FROM similarity_candidates
            ),
            candidate_link_stats AS MATERIALIZED (
                SELECT link.news_id, MAX(link.confidence) AS max_confidence
                FROM news_stock_links link
                JOIN search_candidates candidate ON candidate.id = link.news_id
                GROUP BY link.news_id
            ),
        """
        candidate_source_sql = "FROM search_candidates candidate JOIN news_articles a ON a.id = candidate.id"
        candidate_link_join_sql = "LEFT JOIN candidate_link_stats link_stats ON link_stats.news_id = a.id"

    candidate_sql = f"""
        SELECT
            a.id,
            COALESCE(a.published_at, a.created_at) AS _effective_event_time,
            COALESCE(link_stats.max_confidence, 0) AS max_link_confidence,
            ({text_rank_sql}) AS text_rank,
            ({title_similarity_sql}) AS title_similarity,
            ({summary_similarity_sql}) AS summary_similarity,
            ({title_hit_sql}) AS title_hit,
            ({summary_hit_sql}) AS summary_hit,
            ({score_sql}) AS search_score,
            ({ranking_score_sql}) AS ranking_score
        {candidate_source_sql}
        LEFT JOIN user_news_states s ON s.news_id = a.id AND s.user_id = :user_id
        {candidate_link_join_sql}
        WHERE {" AND ".join(where)}
    """
    if normalized_query:
        ranked_where = ""
        if decoded_cursor:
            ranked_where = """
            WHERE (
                ranking_score < CAST(:cursor_ranking_score AS double precision)
                OR (
                    ranking_score = CAST(:cursor_ranking_score AS double precision)
                    AND _effective_event_time < CAST(:cursor_event_time AS timestamptz)
                )
                OR (
                    ranking_score = CAST(:cursor_ranking_score AS double precision)
                    AND _effective_event_time = CAST(:cursor_event_time AS timestamptz)
                    AND id < :cursor_id
                )
            )
            """
            params.update(
                {
                    "cursor_ranking_score": decoded_cursor["ranking_score"],
                    "cursor_event_time": decoded_cursor["event_time"],
                    "cursor_id": decoded_cursor["id"],
                }
            )
        sql = f"""
            WITH {indexed_candidate_ctes} ranked AS MATERIALIZED (
                {candidate_sql}
            )
            SELECT *
            FROM ranked
            {ranked_where}
            ORDER BY ranking_score DESC, _effective_event_time DESC, id DESC
            LIMIT :limit
        """
    else:
        # Compatibility boundary: the empty-query branch keeps the legacy time
        # ordering and cursor bytes exactly as before K-34.
        sql = f"""
            {candidate_sql}
            ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC
            LIMIT :limit
        """
    selected_rows = fetch_all(sql, params)
    has_more = len(selected_rows) > limit
    selected_page = selected_rows[:limit]
    page_ids = [int(row["id"]) for row in selected_page]
    hydrated_rows = (
        fetch_all(
            """
            SELECT
                a.id, a.legacy_news_id, a.title, a.summary, a.content, a.source,
                a.url, a.published_at, a.news_type, a.language, a.country,
                a.sentiment, a.impact_level, a.credibility_score, a.source_type,
                a.source_confidence, a.source_status, a.revision, a.created_at,
                a.updated_at,
                COALESCE(links.matched_ts_codes, ARRAY[]::text[]) AS matched_ts_codes,
                COALESCE(s.read_at IS NOT NULL, false) AS is_read,
                COALESCE(s.bookmarked, false) AS bookmarked,
                COALESCE(s.hidden, false) AS hidden,
                s.note AS user_note,
                evidence.id AS _ref_id,
                evidence.news_id AS _ref_news_id,
                evidence.legacy_news_id AS _ref_legacy_news_id,
                evidence.news_title AS _ref_news_title,
                evidence.news_source AS _ref_news_source,
                evidence.asset_id AS _ref_asset_id,
                evidence.object_type AS _ref_object_type,
                evidence.storage_backend AS _ref_storage_backend,
                evidence.object_path AS _ref_object_path,
                evidence.content_hash AS _ref_content_hash,
                evidence.byte_size AS _ref_byte_size,
                evidence.retention_until AS _ref_retention_until,
                evidence.status AS _ref_status,
                evidence.metadata AS _ref_metadata,
                evidence.created_at AS _ref_created_at,
                evidence.updated_at AS _ref_updated_at,
                evidence.object_key AS _ref_object_key,
                evidence.bucket AS _ref_bucket,
                evidence.content_type AS _ref_content_type,
                evidence.asset_status AS _ref_asset_status,
                evidence.asset_object_type AS _ref_asset_object_type
            FROM news_articles a
            LEFT JOIN user_news_states s ON s.news_id = a.id AND s.user_id = :user_id
            LEFT JOIN LATERAL (
                SELECT array_agg(DISTINCT link.ts_code ORDER BY link.ts_code) AS matched_ts_codes
                FROM news_stock_links link
                WHERE link.news_id = a.id AND link.ts_code IS NOT NULL
            ) links ON TRUE
            LEFT JOIN LATERAL (
                SELECT dedup.*
                FROM (
                    SELECT DISTINCT ON (public_ref.id) public_ref.*
                    FROM (
                        SELECT r.id, r.news_id, ref_article.legacy_news_id,
                               ref_article.title AS news_title, ref_article.source AS news_source,
                               r.asset_id, r.object_type, r.storage_backend, r.object_path,
                               r.content_hash, r.byte_size, r.retention_until, r.status,
                               r.metadata, r.created_at, r.updated_at, oa.object_key, oa.bucket,
                               oa.content_type, oa.status AS asset_status,
                               oa.object_type AS asset_object_type
                        FROM news_object_refs r
                        JOIN news_articles ref_article ON ref_article.id = r.news_id
                        JOIN object_assets oa ON oa.id = r.asset_id
                        WHERE r.news_id = a.id
                          AND r.object_type = ANY(ARRAY['announcement_pdf','research_pdf','web_snapshot']::text[])
                          AND oa.object_type = ANY(ARRAY['announcement_pdf','research_pdf','web_snapshot_html']::text[])
                          AND r.status = 'active' AND oa.status = 'active'
                        UNION ALL
                        SELECT r.id, r.news_id, ref_article.legacy_news_id,
                               ref_article.title AS news_title, ref_article.source AS news_source,
                               r.asset_id, r.object_type, r.storage_backend, r.object_path,
                               r.content_hash, r.byte_size, r.retention_until, r.status,
                               r.metadata, r.created_at, r.updated_at, oa.object_key, oa.bucket,
                               oa.content_type, oa.status AS asset_status,
                               oa.object_type AS asset_object_type
                        FROM news_object_refs r
                        JOIN news_articles ref_article ON ref_article.id = r.news_id
                        JOIN object_assets oa ON oa.id = r.asset_id
                        WHERE ref_article.legacy_news_id = a.id
                          AND r.object_type = ANY(ARRAY['announcement_pdf','research_pdf','web_snapshot']::text[])
                          AND oa.object_type = ANY(ARRAY['announcement_pdf','research_pdf','web_snapshot_html']::text[])
                          AND r.status = 'active' AND oa.status = 'active'
                    ) public_ref
                    ORDER BY public_ref.id
                ) dedup
                ORDER BY dedup.updated_at DESC, dedup.id DESC
                LIMIT 6
            ) evidence ON TRUE
            WHERE a.id = ANY(:page_ids)
            ORDER BY array_position(:page_ids, a.id), evidence.updated_at DESC, evidence.id DESC
            """,
            {"page_ids": page_ids, "user_id": user_id},
        )
        if page_ids
        else []
    )
    hydrated_by_id = _group_hydrated_news_rows(hydrated_rows)
    rows = [
        {**hydrated_by_id[int(selected["id"])], **dict(selected)}
        for selected in selected_page
        if int(selected["id"]) in hydrated_by_id
    ]

    page_rows = rows
    items: list[dict[str, Any]] = []
    for row in page_rows:
        item = dict(row)
        item.pop("_effective_event_time", None)
        matched_codes = [str(code) for code in (item.get("matched_ts_codes") or [])]
        item["matched_ts_codes"] = matched_codes
        item["related_ts_codes"] = ",".join(matched_codes)
        item["postgres_news_id"] = item["id"]
        item["ranking_explanation"] = {
            "text_rank": float(item.pop("text_rank") or 0),
            "title_similarity": float(item.pop("title_similarity") or 0),
            "summary_similarity": float(item.pop("summary_similarity") or 0),
            "title_exact_hit": bool(item.pop("title_hit") or 0),
            "summary_exact_hit": bool(item.pop("summary_hit") or 0),
            "stock_link_confidence": float(item.get("max_link_confidence") or 0),
            "credibility_score": float(item.get("credibility_score") or 0),
            "formula": "text_rank*1.0 + title_similarity*0.7 + summary_similarity*0.25 + title_hit*0.6 + summary_hit*0.2 + stock_link*0.2 + credibility*0.1",
        }
        if item.get("legacy_news_id") is not None:
            item["id"] = item["legacy_news_id"]
        items.append(item)
    next_cursor = None
    if has_more and page_rows:
        last = page_rows[-1]
        if normalized_query:
            next_cursor = _encode_query_cursor(
                query=normalized_query,
                ranking_score=last["ranking_score"],
                event_time=last["_effective_event_time"],
                news_id=last["id"],
            )
        else:
            next_cursor = _encode_cursor(last["published_at"] or last["created_at"], last["id"])
    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
        "limit": limit,
        "query": normalized_query or None,
        "source": "postgres_news_search",
    }


_EVIDENCE_REF_FIELDS = (
    "id", "news_id", "legacy_news_id", "news_title", "news_source", "asset_id",
    "object_type", "storage_backend", "object_path", "content_hash", "byte_size",
    "retention_until", "status", "metadata", "created_at", "updated_at", "object_key",
    "bucket", "content_type", "asset_status", "asset_object_type",
)


def _group_hydrated_news_rows(rows: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    grouped: dict[int, dict[str, Any]] = {}
    for row in rows:
        news_id = int(row["id"])
        if news_id not in grouped:
            item = {key: value for key, value in dict(row).items() if not key.startswith("_ref_")}
            item["evidence_refs"] = list(item.get("evidence_refs") or [])
            grouped[news_id] = item
        if row.get("_ref_id") is not None:
            grouped[news_id]["evidence_refs"].append(
                {field: row.get(f"_ref_{field}") for field in _EVIDENCE_REF_FIELDS}
            )
    return grouped


def set_user_news_state(
    *,
    user_id: int,
    news_id: int,
    read: bool | None = None,
    bookmarked: bool | None = None,
    hidden: bool | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    assignments: list[str] = ["updated_at = now()"]
    params: dict[str, Any] = {
        "user_id": user_id,
        "news_id": news_id,
        "read_at": datetime.now(timezone.utc) if read else None,
        "bookmarked": bool(bookmarked) if bookmarked is not None else False,
        "hidden": bool(hidden) if hidden is not None else False,
        "note": note,
        "metadata": _json_dumps({"source": "NEWS-002C"}),
    }
    if read is not None:
        assignments.append("read_at = CASE WHEN :read_at IS NULL THEN NULL ELSE :read_at END")
    if bookmarked is not None:
        assignments.append("bookmarked = :bookmarked")
    if hidden is not None:
        assignments.append("hidden = :hidden")
    if note is not None:
        assignments.append("note = :note")

    with session_scope() as session:
        article = session.execute(
            text(
                """
                SELECT id
                FROM news_articles
                WHERE id = :news_id OR legacy_news_id = :news_id
                ORDER BY CASE WHEN id = :news_id THEN 0 ELSE 1 END
                LIMIT 1
                """
            ),
            {"news_id": news_id},
        ).mappings().one_or_none()
        if article is None:
            raise LookupError("news article not found")
        params["pg_news_id"] = int(article["id"])
        row = session.execute(
            text(
                f"""
                INSERT INTO user_news_states (
                    user_id, news_id, read_at, bookmarked, hidden, note, metadata
                )
                VALUES (
                    :user_id, :pg_news_id, :read_at, :bookmarked, :hidden, :note,
                    CAST(:metadata AS jsonb)
                )
                ON CONFLICT (user_id, news_id) DO UPDATE SET
                    {", ".join(assignments)}
                RETURNING *
                """
            ),
            params,
        ).mappings().one()
    return dict(row)


def start_news_ingest_batch(
    *,
    source: str | None,
    provider: str | None,
    requested_by_user_id: int | None = None,
    account_id: int | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    batch_key = f"news-{source or 'mixed'}-{uuid.uuid4().hex[:12]}"
    row = fetch_one_returning(
        """
        INSERT INTO news_ingest_batches (
            batch_key, source, provider, requested_by_user_id, account_id, params
        )
        VALUES (
            :batch_key, :source, :provider, :requested_by_user_id,
            :account_id, CAST(:params AS jsonb)
        )
        RETURNING *
        """,
        {
            "batch_key": batch_key,
            "source": source,
            "provider": provider,
            "requested_by_user_id": requested_by_user_id,
            "account_id": account_id,
            "params": _json_dumps(params or {}),
        },
    )
    return dict(row or {})


def complete_news_ingest_batch(
    batch_id: int,
    *,
    status: str,
    fetched_count: int = 0,
    inserted_count: int = 0,
    updated_count: int = 0,
    skipped_count: int = 0,
    error_count: int = 0,
    error_summary: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    row = fetch_one_returning(
        """
        UPDATE news_ingest_batches
        SET status = :status,
            completed_at = now(),
            fetched_count = :fetched_count,
            inserted_count = :inserted_count,
            updated_count = :updated_count,
            skipped_count = :skipped_count,
            error_count = :error_count,
            error_summary = :error_summary,
            metadata = CAST(:metadata AS jsonb),
            updated_at = now()
        WHERE id = :batch_id
        RETURNING *
        """,
        {
            "batch_id": batch_id,
            "status": status,
            "fetched_count": fetched_count,
            "inserted_count": inserted_count,
            "updated_count": updated_count,
            "skipped_count": skipped_count,
            "error_count": error_count,
            "error_summary": error_summary,
            "metadata": _json_dumps(metadata or {}),
        },
    )
    return dict(row) if row else None
