from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy import text

from src.config.settings import PROJECT_ROOT, project_relative_path
from src.infrastructure.postgres import fetch_all, session_scope

logger = logging.getLogger(__name__)

EXECUTABLE_REPLAY_SOURCES = {
    "sina_roll",
    "eastmoney_global",
    "eastmoney_stock",
    "cninfo",
    "gdelt",
    "tushare",
}


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def title_fingerprint(title: str | None) -> str:
    normalized = re.sub(r"[\s\W_]+", "", str(title or "").lower())
    normalized = re.sub(r"\d{4}[-年]\d{1,2}[-月]\d{1,2}日?", "", normalized)
    normalized = re.sub(r"\d{1,2}:\d{1,2}(:\d{1,2})?", "", normalized)
    return normalized[:120]


def cluster_key_for_article(row: dict[str, Any]) -> tuple[str, str]:
    content_hash = str(row.get("content_hash") or "").strip()
    if content_hash:
        return f"content:{content_hash}", "content_hash"
    fingerprint = title_fingerprint(row.get("title"))
    if fingerprint:
        return f"title:{hashlib.sha1(fingerprint.encode('utf-8')).hexdigest()}", "title_fingerprint"
    return f"news:{row['id']}", "single"


def rebuild_dedup_clusters(*, source: str | None = None, limit: int | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"source": source, "limit": limit}
    where = ["COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'"]
    if source:
        where.append("source = :source")
    limit_clause = "LIMIT :limit" if limit is not None else ""

    with session_scope() as session:
        rows = [
            dict(row)
            for row in session.execute(
                text(
                    f"""
                    SELECT id, title, source, content_hash,
                           COALESCE(published_at, created_at) AS sort_time
                    FROM news_articles
                    WHERE {" AND ".join(where)}
                    ORDER BY id
                    {limit_clause}
                    """
                ),
                params,
            ).mappings().all()
        ]

        grouped: dict[str, dict[str, Any]] = {}
        for row in rows:
            cluster_key, rule = cluster_key_for_article(row)
            fingerprint = title_fingerprint(row.get("title"))
            group = grouped.setdefault(
                cluster_key,
                {
                    "cluster_key": cluster_key,
                    "rule": rule,
                    "title_fingerprint": fingerprint,
                    "content_hash": row.get("content_hash"),
                    "rows": [],
                },
            )
            group["rows"].append(row)

        clusters = 0
        members = 0
        for group in grouped.values():
            if len(group["rows"]) < 2:
                continue
            sorted_rows = sorted(group["rows"], key=lambda item: (item.get("sort_time") is None, item.get("sort_time"), item["id"]))
            canonical = sorted_rows[0]
            cluster_id = int(
                session.execute(
                    text(
                        """
                        INSERT INTO news_dedup_clusters (
                            cluster_key, canonical_news_id, title_fingerprint,
                            content_hash, status, metadata
                        )
                        VALUES (
                            :cluster_key, :canonical_news_id, :title_fingerprint,
                            :content_hash, 'active', CAST(:metadata AS jsonb)
                        )
                        ON CONFLICT (cluster_key) DO UPDATE SET
                            canonical_news_id = EXCLUDED.canonical_news_id,
                            title_fingerprint = EXCLUDED.title_fingerprint,
                            content_hash = EXCLUDED.content_hash,
                            status = 'active',
                            metadata = EXCLUDED.metadata,
                            updated_at = now()
                        RETURNING id
                        """
                    ),
                    {
                        "cluster_key": group["cluster_key"],
                        "canonical_news_id": canonical["id"],
                        "title_fingerprint": group["title_fingerprint"],
                        "content_hash": group["content_hash"],
                        "metadata": _json_dumps({"rule": group["rule"], "source_filter": source, "member_count": len(group["rows"])}),
                    },
                ).scalar_one()
            )
            session.execute(text("DELETE FROM news_dedup_cluster_members WHERE cluster_id = :cluster_id"), {"cluster_id": cluster_id})
            for row in sorted_rows:
                role = "canonical" if int(row["id"]) == int(canonical["id"]) else "duplicate"
                session.execute(
                    text(
                        """
                        INSERT INTO news_dedup_cluster_members (
                            cluster_id, news_id, member_role, similarity,
                            dedup_rule, source, metadata
                        )
                        VALUES (
                            :cluster_id, :news_id, :member_role, :similarity,
                            :dedup_rule, :source, CAST(:metadata AS jsonb)
                        )
                        ON CONFLICT (cluster_id, news_id) DO UPDATE SET
                            member_role = EXCLUDED.member_role,
                            similarity = EXCLUDED.similarity,
                            dedup_rule = EXCLUDED.dedup_rule,
                            source = EXCLUDED.source,
                            metadata = EXCLUDED.metadata
                        """
                    ),
                    {
                        "cluster_id": cluster_id,
                        "news_id": row["id"],
                        "member_role": role,
                        "similarity": 1.0 if group["rule"] == "content_hash" else 0.92,
                        "dedup_rule": group["rule"],
                        "source": row.get("source"),
                        "metadata": _json_dumps({"title_fingerprint": title_fingerprint(row.get("title"))}),
                    },
                )
                members += 1
            clusters += 1

        stale = session.execute(
            text(
                """
                UPDATE news_dedup_clusters c
                SET status = 'inactive',
                    updated_at = now(),
                    metadata = c.metadata || '{"inactive_reason":"no active members"}'::jsonb
                WHERE status = 'active'
                  AND NOT EXISTS (
                      SELECT 1
                      FROM news_dedup_cluster_members m
                      WHERE m.cluster_id = c.id
                  )
                RETURNING c.id
                """
            )
        ).all()
        totals = {
            "clusters": int(session.execute(text("SELECT COUNT(*) FROM news_dedup_clusters WHERE status = 'active'")).scalar_one()),
            "members": int(session.execute(text("SELECT COUNT(*) FROM news_dedup_cluster_members")).scalar_one()),
        }
        similarity_result = _rebuild_cross_source_similarity_clusters(session, source=source, limit=limit)
    return {
        "processed_articles": len(rows),
        "clusters_touched": clusters,
        "members_touched": members,
        "similarity_clusters_touched": similarity_result["clusters_touched"],
        "similarity_members_touched": similarity_result["members_touched"],
        "stale_clusters_inactivated": len(stale),
        "target_totals": totals,
    }


def _rebuild_cross_source_similarity_clusters(
    session: Any,
    *,
    source: str | None,
    limit: int | None,
    threshold: float = 0.62,
) -> dict[str, int]:
    where = [
        "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'",
        "COALESCE(b.source_status, 'ACTIVE') <> 'RETRACTED'",
        "a.id < b.id",
        "a.source IS DISTINCT FROM b.source",
        "COALESCE(a.content_hash, '') IS DISTINCT FROM COALESCE(b.content_hash, '')",
        "similarity(a.title, b.title) >= :threshold",
    ]
    params: dict[str, Any] = {"threshold": threshold, "limit": max(1, min(int(limit or 200), 1000))}
    if source:
        where.append("(a.source = :source OR b.source = :source)")
        params["source"] = source
    try:
        pairs = [
            dict(row)
            for row in session.execute(
                text(
                    f"""
                    SELECT
                        a.id AS a_id,
                        b.id AS b_id,
                        a.source AS a_source,
                        b.source AS b_source,
                        a.title AS a_title,
                        b.title AS b_title,
                        similarity(a.title, b.title) AS title_similarity,
                        LEAST(COALESCE(a.published_at, a.created_at), COALESCE(b.published_at, b.created_at)) AS sort_time
                    FROM news_articles a
                    JOIN news_articles b ON true
                    WHERE {" AND ".join(where)}
                    ORDER BY title_similarity DESC, sort_time DESC
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings().all()
        ]
    except Exception:
        logger.warning(
            "failed to rebuild cross-source news similarity clusters source=%s limit=%s threshold=%s",
            source,
            limit,
            threshold,
            exc_info=True,
        )
        return {"clusters_touched": 0, "members_touched": 0}

    clusters = 0
    members = 0
    for pair in pairs:
        canonical_id = int(pair["a_id"])
        duplicate_id = int(pair["b_id"])
        cluster_key = f"similarity:{canonical_id}:{duplicate_id}"
        cluster_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO news_dedup_clusters (
                        cluster_key, canonical_news_id, title_fingerprint,
                        content_hash, status, metadata
                    )
                    VALUES (
                        :cluster_key, :canonical_news_id, :title_fingerprint,
                        NULL, 'active', CAST(:metadata AS jsonb)
                    )
                    ON CONFLICT (cluster_key) DO UPDATE SET
                        canonical_news_id = EXCLUDED.canonical_news_id,
                        title_fingerprint = EXCLUDED.title_fingerprint,
                        status = 'active',
                        metadata = EXCLUDED.metadata,
                        updated_at = now()
                    RETURNING id
                    """
                ),
                {
                    "cluster_key": cluster_key,
                    "canonical_news_id": canonical_id,
                    "title_fingerprint": title_fingerprint(pair.get("a_title")),
                    "metadata": _json_dumps(
                        {
                            "rule": "cross_source_title_similarity",
                            "source_filter": source,
                            "title_similarity": float(pair["title_similarity"] or 0),
                            "sources": [pair.get("a_source"), pair.get("b_source")],
                        }
                    ),
                },
            ).scalar_one()
        )
        session.execute(text("DELETE FROM news_dedup_cluster_members WHERE cluster_id = :cluster_id"), {"cluster_id": cluster_id})
        for news_id, role, member_source, title in (
            (canonical_id, "canonical", pair.get("a_source"), pair.get("a_title")),
            (duplicate_id, "duplicate", pair.get("b_source"), pair.get("b_title")),
        ):
            session.execute(
                text(
                    """
                    INSERT INTO news_dedup_cluster_members (
                        cluster_id, news_id, member_role, similarity,
                        dedup_rule, source, metadata
                    )
                    VALUES (
                        :cluster_id, :news_id, :member_role, :similarity,
                        'cross_source_title_similarity', :source, CAST(:metadata AS jsonb)
                    )
                    ON CONFLICT (cluster_id, news_id) DO UPDATE SET
                        member_role = EXCLUDED.member_role,
                        similarity = EXCLUDED.similarity,
                        dedup_rule = EXCLUDED.dedup_rule,
                        source = EXCLUDED.source,
                        metadata = EXCLUDED.metadata
                    """
                ),
                {
                    "cluster_id": cluster_id,
                    "news_id": news_id,
                    "member_role": role,
                    "similarity": float(pair["title_similarity"] or 0),
                    "source": member_source,
                    "metadata": _json_dumps({"title_fingerprint": title_fingerprint(title)}),
                },
            )
            members += 1
        clusters += 1
    return {"clusters_touched": clusters, "members_touched": members}


def list_dedup_clusters(*, limit: int = 20) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT c.id, c.cluster_key, c.canonical_news_id, c.title_fingerprint,
               c.content_hash, c.status, c.metadata, COUNT(m.id) AS member_count,
               ca.title AS canonical_title
        FROM news_dedup_clusters c
        JOIN news_dedup_cluster_members m ON m.cluster_id = c.id
        LEFT JOIN news_articles ca ON ca.id = c.canonical_news_id
        WHERE c.status = 'active'
        GROUP BY c.id, ca.title
        ORDER BY COUNT(m.id) DESC, c.updated_at DESC
        LIMIT :limit
        """,
        {"limit": max(1, min(limit, 100))},
    )


def link_batch_article(
    *,
    batch_id: int,
    news_id: int | None,
    legacy_news_id: int | None,
    action: str,
    source: str | None = None,
    url_hash: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        with session_scope() as session:
            resolved_news_id = news_id
            if resolved_news_id is None and legacy_news_id is not None:
                resolved_news_id = session.execute(
                    text("SELECT id FROM news_articles WHERE legacy_news_id = :legacy_news_id"),
                    {"legacy_news_id": legacy_news_id},
                ).scalar_one_or_none()
            row = session.execute(
                text(
                    """
                    INSERT INTO news_ingest_batch_articles (
                        batch_id, news_id, legacy_news_id, action, source, url_hash, metadata
                    )
                    VALUES (
                        :batch_id, :news_id, :legacy_news_id, :action,
                        :source, :url_hash, CAST(:metadata AS jsonb)
                    )
                    RETURNING *
                    """
                ),
                {
                    "batch_id": batch_id,
                    "news_id": resolved_news_id,
                    "legacy_news_id": legacy_news_id,
                    "action": action,
                    "source": source,
                    "url_hash": url_hash,
                    "metadata": _json_dumps(metadata or {}),
                },
            ).mappings().one()
        return dict(row)
    except Exception:
        return None


def _coerce_json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _sources_from_batch(batch: Any, params: dict[str, Any]) -> list[str]:
    raw_sources = params.get("sources")
    if isinstance(raw_sources, list):
        sources = [str(source).strip() for source in raw_sources if str(source).strip()]
    else:
        sources = [part.strip() for part in str(batch["source"] or "").split(",") if part.strip()]
    return [source for source in sources if source in EXECUTABLE_REPLAY_SOURCES]


def replay_news_ingest_batch(
    batch_id: int,
    *,
    dry_run: bool = True,
    requested_by_user_id: int | None = None,
    account_id: int | None = None,
    limit_per_source: int | None = None,
    ts_codes: list[str] | None = None,
    days: int | None = None,
) -> dict[str, Any]:
    with session_scope() as session:
        batch = session.execute(
            text("SELECT * FROM news_ingest_batches WHERE id = :batch_id"),
            {"batch_id": batch_id},
        ).mappings().one_or_none()
        if batch is None:
            raise LookupError("news ingest batch not found")
        rows = session.execute(
            text(
                """
                SELECT action, COUNT(*) AS count
                FROM news_ingest_batch_articles
                WHERE batch_id = :batch_id
                GROUP BY action
                ORDER BY action
                """
            ),
            {"batch_id": batch_id},
        ).mappings().all()
    params = _coerce_json_dict(batch.get("params"))
    sources = _sources_from_batch(batch, params)
    effective_limit = max(1, min(int(limit_per_source or params.get("limit_per_source") or 20), 100))
    effective_days = max(1, min(int(days or params.get("days") or 7), 365))
    effective_ts_codes = [
        str(code).strip().upper()
        for code in (ts_codes if ts_codes is not None else params.get("ts_codes") or [])
        if str(code).strip()
    ]
    effective_account_id = account_id if account_id is not None else batch.get("account_id")
    plan = {
        "batch_id": batch_id,
        "batch_key": batch["batch_key"],
        "dry_run": dry_run,
        "source": batch["source"],
        "provider": batch["provider"],
        "original_status": batch["status"],
        "article_actions": [dict(row) for row in rows],
        "replay_supported": bool(sources),
        "execution_supported": bool(sources),
        "executable_sources": sources,
        "effective_params": {
            "sources": sources,
            "limit_per_source": effective_limit,
            "ts_codes": effective_ts_codes,
            "days": effective_days,
            "account_id": effective_account_id,
        },
    }
    if dry_run:
        plan["reason"] = (
            "Dry-run only. Submit dry_run=false to refetch executable sources with clamped params and write a new ingest batch."
            if sources
            else "No executable source found for this batch."
        )
        return plan
    if not sources:
        return {**plan, "executed": False, "error": "no executable source found for this batch"}

    from src.services.news_service import sync_news

    result = sync_news(
        sources=sources,
        limit_per_source=effective_limit,
        user_id=requested_by_user_id,
        account_id=effective_account_id,
        ts_codes=effective_ts_codes,
        days=effective_days,
    )
    return {**plan, "executed": True, "result": result, "replay_batch_id": result.get("batch_id")}


def register_news_object_ref(
    *,
    news_id: int,
    object_type: str,
    object_path: str,
    storage_backend: str = "local",
    asset_id: int | None = None,
    content_hash: str | None = None,
    byte_size: int | None = None,
    metadata: dict[str, Any] | None = None,
    assume_postgres_id: bool = False,
) -> dict[str, Any]:
    path = Path(object_path)
    normalized_path = project_relative_path(path) if path.is_absolute() and str(path).startswith(str(PROJECT_ROOT)) else object_path
    with session_scope() as session:
        article_id = int(news_id)
        if not assume_postgres_id:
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
            article_id = int(article["id"])
        row = session.execute(
            text(
                """
                INSERT INTO news_object_refs (
                    news_id, asset_id, object_type, storage_backend, object_path,
                    content_hash, byte_size, metadata
                )
                VALUES (
                    :news_id, :asset_id, :object_type, :storage_backend, :object_path,
                    :content_hash, :byte_size, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (news_id, object_type, object_path) DO UPDATE SET
                    asset_id = COALESCE(EXCLUDED.asset_id, news_object_refs.asset_id),
                    storage_backend = EXCLUDED.storage_backend,
                    content_hash = EXCLUDED.content_hash,
                    byte_size = EXCLUDED.byte_size,
                    metadata = EXCLUDED.metadata,
                    updated_at = now()
                RETURNING *
                """
            ),
            {
                "news_id": article_id,
                "asset_id": asset_id,
                "object_type": object_type,
                "storage_backend": storage_backend,
                "object_path": normalized_path,
                "content_hash": content_hash,
                "byte_size": byte_size,
                "metadata": _json_dumps(metadata or {}),
            },
        ).mappings().one()
    return dict(row)
