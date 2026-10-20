from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from collections.abc import Callable
from dataclasses import asdict
from datetime import date, datetime
import json
from typing import Any

from src.services.news.search_vector_sql import search_vector_expr
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_val
from src.services.news_service import (
    NewsItem,
    _content_hash,
    _render_news_web_snapshot,
)
from src.services.providers.object_storage_service import register_object_assets_bulk, store_bytes_unregistered

NEWS_POSTPROCESS_DEFAULT_LIMIT = 20000
NEWS_POSTPROCESS_DEFAULT_OBJECT_LIMIT = 5000
NEWS_POSTPROCESS_DEFAULT_OBJECT_WORKERS = 32
NEWS_POSTPROCESS_DEFAULT_MAX_ROUNDS = 200


def _normalize_sources(sources: list[str] | str | None) -> list[str]:
    if sources is None:
        return []
    raw = [sources] if isinstance(sources, str) else list(sources)
    return sorted({str(value).strip() for value in raw if str(value).strip()})


def _base_where(
    *,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    only_active: bool = True,
) -> tuple[list[str], dict[str, Any]]:
    where: list[str] = []
    params: dict[str, Any] = {}
    normalized_sources = _normalize_sources(sources)
    if only_active:
        where.append("COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'")
    if normalized_sources:
        where.append("source = ANY(:sources)")
        params["sources"] = normalized_sources
    if start_date is not None:
        where.append("COALESCE(published_at, created_at)::date >= :start_date")
        params["start_date"] = start_date
    if end_date is not None:
        where.append("COALESCE(published_at, created_at)::date <= :end_date")
        params["end_date"] = end_date
    return where, params


def refresh_news_search_vectors_backfill(
    *,
    limit: int = NEWS_POSTPROCESS_DEFAULT_LIMIT,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    where, params = _base_where(sources=sources, start_date=start_date, end_date=end_date)
    where.append("search_vector IS NULL")
    params["limit"] = max(1, int(limit))
    rows = fetch_all(
        f"""
        WITH target AS (
            SELECT id
            FROM news_articles
            WHERE {" AND ".join(where)}
            ORDER BY id
            LIMIT :limit
        )
                -- 写口意图[news_articles:search-vector-批量补]·tsvector 重建(谓词可变)·时钟:bump updated_at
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
    return {"updated": len(rows), "limit": params["limit"]}


def _count_news_rows(where: list[str], params: dict[str, Any]) -> int:
    return int(
        fetch_val(
            f"""
            SELECT COUNT(*)
            FROM news_articles
            WHERE {" AND ".join(where)}
            """,
            params,
        )
        or 0
    )


def _search_vector_backlog_count(
    *,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> int:
    where, params = _base_where(sources=sources, start_date=start_date, end_date=end_date)
    where.append("search_vector IS NULL")
    return _count_news_rows(where, params)


def _version_source_backlog_count(
    *,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> int:
    where, params = _base_where(sources=sources, start_date=start_date, end_date=end_date)
    where.append(
        """
        (
            NOT EXISTS (
                SELECT 1 FROM news_article_versions v
                WHERE v.news_id = news_articles.id
                  AND v.version_no = COALESCE(news_articles.revision, 1)
            )
            OR NOT EXISTS (
                SELECT 1 FROM news_source_links s
                WHERE s.news_id = news_articles.id
                  AND s.source = COALESCE(news_articles.source, 'unknown')
                  AND s.url_hash IS NOT DISTINCT FROM news_articles.url_hash
            )
        )
        """
    )
    return _count_news_rows(where, params)


def backfill_news_versions_and_sources(
    *,
    limit: int = NEWS_POSTPROCESS_DEFAULT_LIMIT,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    if cancel_check is not None and cancel_check():
        return {"processed": 0, "planned": 0, "cancelled": True, "mode": "bulk_sql_cte"}
    where, params = _base_where(sources=sources, start_date=start_date, end_date=end_date)
    where.append(
        """
        (
            NOT EXISTS (
                SELECT 1 FROM news_article_versions v
                WHERE v.news_id = news_articles.id
                  AND v.version_no = COALESCE(news_articles.revision, 1)
            )
            OR NOT EXISTS (
                SELECT 1 FROM news_source_links s
                WHERE s.news_id = news_articles.id
                  AND s.source = COALESCE(news_articles.source, 'unknown')
                  AND s.url_hash IS NOT DISTINCT FROM news_articles.url_hash
            )
        )
        """
    )
    params["limit"] = max(1, int(limit))
    row = fetch_one(
        f"""
        WITH target AS MATERIALIZED (
            SELECT *
            FROM news_articles
            WHERE {" AND ".join(where)}
            ORDER BY id
            LIMIT :limit
        ),
        version_rows AS (
        INSERT INTO news_article_versions (
            news_id, version_no, title, summary, content, content_hash,
            source_status, captured_at, metadata
        )
        SELECT
            t.id,
            COALESCE(t.revision, 1),
            COALESCE(t.title, '(无标题)'),
            t.summary,
            t.content,
            t.content_hash,
            COALESCE(t.source_status, 'ACTIVE'),
            COALESCE(t.last_changed_at, t.updated_at, t.created_at, now()),
            jsonb_build_object(
                'source', 'postgres_news_writer_bulk',
                'legacy_news_id', t.legacy_news_id
            )
        FROM target t
        ON CONFLICT (news_id, version_no) DO UPDATE SET
            title = EXCLUDED.title,
            summary = EXCLUDED.summary,
            content = EXCLUDED.content,
            content_hash = EXCLUDED.content_hash,
            source_status = EXCLUDED.source_status,
            metadata = EXCLUDED.metadata
        RETURNING news_id
        ),
        source_rows AS (
        INSERT INTO news_source_links (
            news_id, source, url, url_hash, source_status, published_at,
            unavailable_at, retracted_at, metadata
        )
        SELECT
            t.id,
            COALESCE(t.source, 'unknown'),
            t.url,
            t.url_hash,
            COALESCE(t.source_status, 'ACTIVE'),
            t.published_at,
            t.unavailable_at,
            t.retracted_at,
            jsonb_build_object(
                'source', 'postgres_news_writer_bulk',
                'legacy_news_id', t.legacy_news_id
            )
        FROM target t
        ON CONFLICT (news_id, source, url_hash) DO UPDATE SET
            url = EXCLUDED.url,
            source_status = EXCLUDED.source_status,
            published_at = EXCLUDED.published_at,
            unavailable_at = EXCLUDED.unavailable_at,
            retracted_at = EXCLUDED.retracted_at,
            metadata = EXCLUDED.metadata
        RETURNING news_id
        )
        SELECT
            (SELECT COUNT(*) FROM target) AS planned,
            (SELECT COUNT(*) FROM version_rows) AS version_rows,
            (SELECT COUNT(*) FROM source_rows) AS source_rows
        """,
        params,
    )
    planned = int(row.get("planned") or 0)
    return {
        "processed": planned,
        "planned": planned,
        "version_rows": int(row.get("version_rows") or 0),
        "source_rows": int(row.get("source_rows") or 0),
        "cancelled": False,
        "mode": "bulk_sql_cte",
    }


def _object_candidate_rows(
    *,
    limit: int,
    sources: list[str] | str | None,
    start_date: date | None,
    end_date: date | None,
    include_raw_json: bool,
    include_web_snapshot: bool,
) -> list[dict[str, Any]]:
    if not include_raw_json and not include_web_snapshot:
        return []
    missing_checks: list[str] = []
    if include_raw_json:
        missing_checks.append(
            """
            NOT EXISTS (
                SELECT 1 FROM news_object_refs r
                WHERE r.news_id = news_articles.id
                  AND r.object_type = 'raw_json'
                  AND COALESCE(r.status, 'active') = 'active'
            )
            """
        )
    if include_web_snapshot:
        missing_checks.append(
            """
            NOT EXISTS (
                SELECT 1 FROM news_object_refs r
                WHERE r.news_id = news_articles.id
                  AND r.object_type = 'web_snapshot'
                  AND COALESCE(r.status, 'active') = 'active'
            )
            """
        )
    where, params = _base_where(sources=sources, start_date=start_date, end_date=end_date)
    where.append("(" + " OR ".join(missing_checks) + ")")
    params["limit"] = max(1, int(limit))
    return fetch_all(
        f"""
        SELECT
            *,
            EXISTS (
                SELECT 1 FROM news_object_refs r
                WHERE r.news_id = news_articles.id
                  AND r.object_type = 'raw_json'
                  AND COALESCE(r.status, 'active') = 'active'
            ) AS has_raw_json,
            EXISTS (
                SELECT 1 FROM news_object_refs r
                WHERE r.news_id = news_articles.id
                  AND r.object_type = 'web_snapshot'
                  AND COALESCE(r.status, 'active') = 'active'
            ) AS has_web_snapshot
        FROM news_articles
        WHERE {" AND ".join(where)}
        ORDER BY id
        LIMIT :limit
        """,
        params,
    )


def _object_ref_backlog_count(
    *,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    include_raw_json: bool = True,
    include_web_snapshot: bool = True,
) -> int:
    if not include_raw_json and not include_web_snapshot:
        return 0
    missing_checks: list[str] = []
    if include_raw_json:
        missing_checks.append(
            """
            NOT EXISTS (
                SELECT 1 FROM news_object_refs r
                WHERE r.news_id = news_articles.id
                  AND r.object_type = 'raw_json'
                  AND COALESCE(r.status, 'active') = 'active'
            )
            """
        )
    if include_web_snapshot:
        missing_checks.append(
            """
            NOT EXISTS (
                SELECT 1 FROM news_object_refs r
                WHERE r.news_id = news_articles.id
                  AND r.object_type = 'web_snapshot'
                  AND COALESCE(r.status, 'active') = 'active'
            )
            """
        )
    where, params = _base_where(sources=sources, start_date=start_date, end_date=end_date)
    where.append("(" + " OR ".join(missing_checks) + ")")
    return _count_news_rows(where, params)


def _news_item_from_row(row: dict[str, Any]) -> NewsItem:
    return NewsItem(
        title=str(row.get("title") or "(无标题)"),
        summary=row.get("summary"),
        content=row.get("content"),
        source=str(row.get("source") or "unknown"),
        url=row.get("url"),
        published_at=row.get("published_at"),
        related_ts_codes=None,
        related_industries=None,
        sentiment=row.get("sentiment"),
        impact_level=row.get("impact_level"),
        credibility_score=row.get("credibility_score"),
        news_type=row.get("news_type"),
        source_type=row.get("source_type"),
        language=row.get("language"),
        country=row.get("country"),
        source_confidence=row.get("source_confidence"),
    )


def backfill_news_object_refs(
    *,
    limit: int = NEWS_POSTPROCESS_DEFAULT_OBJECT_LIMIT,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    include_raw_json: bool = True,
    include_web_snapshot: bool = True,
    workers: int | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    rows = _object_candidate_rows(
        limit=limit,
        sources=sources,
        start_date=start_date,
        end_date=end_date,
        include_raw_json=include_raw_json,
        include_web_snapshot=include_web_snapshot,
    )
    worker_count = max(1, min(int(workers or 1), 32))
    if worker_count <= 1 or len(rows) <= 1:
        raw_attempted = 0
        web_attempted = 0
        processed = 0
        asset_objects: list[dict[str, Any]] = []
        ref_rows: list[dict[str, Any]] = []
        for row in rows:
            if cancel_check is not None and cancel_check():
                _bulk_register_prepared_object_refs(asset_objects, ref_rows)
                return {
                    "processed": processed,
                    "planned": len(rows),
                    "raw_json_attempted": raw_attempted,
                    "web_snapshot_attempted": web_attempted,
                    "cancelled": True,
                    "workers": worker_count,
                    "mode": "bulk_object_asset_refs",
                }
            result = _prepare_object_ref_row(
                row,
                include_raw_json=include_raw_json,
                include_web_snapshot=include_web_snapshot,
            )
            raw_attempted += int(result.get("raw_json_attempted") or 0)
            web_attempted += int(result.get("web_snapshot_attempted") or 0)
            asset_objects.extend(result.get("asset_objects") or [])
            ref_rows.extend(result.get("ref_rows") or [])
            processed += 1
        _bulk_register_prepared_object_refs(asset_objects, ref_rows)
        return {
            "processed": processed,
            "planned": len(rows),
            "raw_json_attempted": raw_attempted,
            "web_snapshot_attempted": web_attempted,
            "cancelled": False,
            "workers": worker_count,
            "mode": "bulk_object_asset_refs",
        }

    raw_attempted = 0
    web_attempted = 0
    processed = 0
    asset_objects: list[dict[str, Any]] = []
    ref_rows: list[dict[str, Any]] = []
    # legit 独立并发(最后清理车重盘 2026-07-09·留):cancel 时 mid-stream flush——循环内检测到
    # 取消先把已积累 asset_objects/ref_rows 批量落库再返回 cancelled 结果;run_parallel_pool 的
    # cancel 只停止提交、无 caller 侧中途落库挂点,硬并会丢「取消不丢已备好资产」语义
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        futures = [
            executor.submit(
                _prepare_object_ref_row,
                row,
                include_raw_json=include_raw_json,
                include_web_snapshot=include_web_snapshot,
            )
            for row in rows
        ]
        for future in as_completed(futures):
            result = future.result()
            raw_attempted += int(result.get("raw_json_attempted") or 0)
            web_attempted += int(result.get("web_snapshot_attempted") or 0)
            asset_objects.extend(result.get("asset_objects") or [])
            ref_rows.extend(result.get("ref_rows") or [])
            processed += 1
            if cancel_check is not None and cancel_check():
                _bulk_register_prepared_object_refs(asset_objects, ref_rows)
                return {
                    "processed": processed,
                    "planned": len(rows),
                    "raw_json_attempted": raw_attempted,
                    "web_snapshot_attempted": web_attempted,
                    "cancelled": True,
                    "workers": worker_count,
                    "mode": "bulk_object_asset_refs",
                }
    _bulk_register_prepared_object_refs(asset_objects, ref_rows)
    return {
        "processed": processed,
        "planned": len(rows),
        "raw_json_attempted": raw_attempted,
        "web_snapshot_attempted": web_attempted,
        "cancelled": False,
        "workers": worker_count,
        "mode": "bulk_object_asset_refs",
    }


def _prepare_object_ref_row(
    row: dict[str, Any],
    *,
    include_raw_json: bool,
    include_web_snapshot: bool,
) -> dict[str, Any]:
    raw_attempted = 0
    web_attempted = 0
    asset_objects: list[dict[str, Any]] = []
    ref_rows: list[dict[str, Any]] = []
    item = _news_item_from_row(row)
    content_hash = str(row.get("content_hash") or _content_hash(item))
    news_id = int(row.get("id"))
    news_row = {
        **row,
        "postgres_news_id": news_id,
        "pg_news_id": news_id,
    }
    if include_raw_json and not bool(row.get("has_raw_json")):
        payload = {
            "schema": "news.raw_json.v1",
            "postgres_news_id": news_id,
            "legacy_news_id": row.get("legacy_news_id") or row.get("id"),
            "content_hash": content_hash,
            "item": asdict(item),
            "stored_at": datetime.now().isoformat(timespec="seconds"),
        }
        data = json.dumps(payload, ensure_ascii=False, default=str, sort_keys=True).encode("utf-8")
        asset = store_bytes_unregistered(
            data,
            object_type="raw_news_json",
            filename=f"{news_id}.json",
            content_type="application/json",
            retention_days=3650,
            metadata={
                "source": item.source,
                "news_type": item.news_type,
                "content_hash": content_hash,
            },
        )
        asset_objects.append(asset)
        ref_rows.append(
            {
                "news_id": news_id,
                "object_key": asset["object_key"],
                "object_type": "raw_json",
                "object_path": str(asset["object_path"]),
                "storage_backend": str(asset["storage_backend"]),
                "content_hash": str(asset["content_hash"]),
                "byte_size": int(asset["byte_size"]),
                "metadata": {
                    "source": item.source,
                    "content_hash": content_hash,
                    "schema": "news.raw_json.v1",
                },
            }
        )
        raw_attempted += 1
    if include_web_snapshot and not bool(row.get("has_web_snapshot")):
        html_text = _render_news_web_snapshot(news_row, item=item)
        asset = store_bytes_unregistered(
            html_text.encode("utf-8"),
            object_type="web_snapshot_html",
            filename=f"{news_id}.html",
            content_type="text/html; charset=utf-8",
            retention_days=3650,
            metadata={
                "source": item.source,
                "news_type": item.news_type,
                "url": item.url,
                "content_hash": content_hash,
            },
        )
        asset_objects.append(asset)
        ref_rows.append(
            {
                "news_id": news_id,
                "object_key": asset["object_key"],
                "object_type": "web_snapshot",
                "object_path": str(asset["object_path"]),
                "storage_backend": str(asset["storage_backend"]),
                "content_hash": str(asset["content_hash"]),
                "byte_size": int(asset["byte_size"]),
                "metadata": {
                    "source": item.source,
                    "url": item.url,
                    "content_hash": content_hash,
                    "schema": "news.web_snapshot.v1",
                },
            }
        )
        web_attempted += 1
    return {
        "raw_json_attempted": raw_attempted,
        "web_snapshot_attempted": web_attempted,
        "asset_objects": asset_objects,
        "ref_rows": ref_rows,
    }


def _bulk_register_prepared_object_refs(
    asset_objects: list[dict[str, Any]],
    ref_rows: list[dict[str, Any]],
) -> int:
    if not asset_objects or not ref_rows:
        return 0
    assets_by_key = register_object_assets_bulk(asset_objects)
    payloads: list[dict[str, Any]] = []
    for row in ref_rows:
        asset = assets_by_key.get(str(row["object_key"]))
        if asset is None:
            continue
        payloads.append(
            {
                "news_id": int(row["news_id"]),
                "asset_id": int(asset["id"]),
                "object_type": str(row["object_type"]),
                "storage_backend": str(row["storage_backend"]),
                "object_path": str(row["object_path"]),
                "content_hash": row.get("content_hash"),
                "byte_size": int(row.get("byte_size") or 0),
                "metadata": json.dumps(row.get("metadata") or {}, ensure_ascii=False, default=str),
            }
        )
    if not payloads:
        return 0
    execute(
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
            status = 'active',
            updated_at = now()
        """,
        payloads,
    )
    return len(payloads)


def news_postprocess_backlog_audit(
    *,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    include_search_vectors: bool = True,
    include_versions: bool = True,
    include_object_refs: bool = True,
    include_raw_json: bool = True,
    include_web_snapshot: bool = True,
) -> dict[str, Any]:
    audit: dict[str, Any] = {}
    if include_search_vectors:
        audit["search_vectors"] = _search_vector_backlog_count(
            sources=sources,
            start_date=start_date,
            end_date=end_date,
        )
    if include_versions:
        audit["versions_sources"] = _version_source_backlog_count(
            sources=sources,
            start_date=start_date,
            end_date=end_date,
        )
    if include_object_refs:
        audit["object_refs"] = _object_ref_backlog_count(
            sources=sources,
            start_date=start_date,
            end_date=end_date,
            include_raw_json=include_raw_json,
            include_web_snapshot=include_web_snapshot,
        )
    audit["total"] = sum(int(value or 0) for value in audit.values())
    return audit


def _merge_batch_result(total: dict[str, Any], batch: dict[str, Any], *, count_key: str) -> None:
    total["rounds"] = int(total.get("rounds") or 0) + 1
    total["last_batch"] = batch
    total[count_key] = int(total.get(count_key) or 0) + int(batch.get(count_key) or 0)
    for key in ("planned", "raw_json_attempted", "web_snapshot_attempted"):
        if key in batch:
            total[key] = int(total.get(key) or 0) + int(batch.get(key) or 0)
    if batch.get("cancelled"):
        total["cancelled"] = True


def _batch_result_count(result: dict[str, Any], count_key: str) -> int:
    return int(result.get(count_key) or 0)


def backfill_news_postprocess(
    *,
    limit: int = NEWS_POSTPROCESS_DEFAULT_LIMIT,
    object_limit: int | None = None,
    sources: list[str] | str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    include_search_vectors: bool = True,
    include_versions: bool = True,
    include_object_refs: bool = True,
    include_raw_json: bool = True,
    include_web_snapshot: bool = True,
    object_workers: int | None = None,
    run_until_empty: bool = True,
    max_rounds: int = NEWS_POSTPROCESS_DEFAULT_MAX_ROUNDS,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    steps: list[str] = []
    if include_search_vectors:
        steps.append("search_vectors")
    if include_versions:
        steps.append("versions_sources")
    if include_object_refs:
        steps.append("object_refs")
    total = len(steps)
    batch_limit = max(1, int(limit))
    batch_object_limit = max(
        1,
        int(object_limit if object_limit is not None else min(batch_limit, NEWS_POSTPROCESS_DEFAULT_OBJECT_LIMIT)),
    )
    rounds_limit = max(1, int(max_rounds))
    results: dict[str, Any] = {}
    backlog_before = news_postprocess_backlog_audit(
        sources=sources,
        start_date=start_date,
        end_date=end_date,
        include_search_vectors=include_search_vectors,
        include_versions=include_versions,
        include_object_refs=include_object_refs,
        include_raw_json=include_raw_json,
        include_web_snapshot=include_web_snapshot,
    )
    if progress_callback is not None:
        progress_callback(0, total, "news postprocess prepared")

    current = 0
    if include_search_vectors:
        if cancel_check is not None and cancel_check():
            return {"cancelled": True, "completed_steps": current, "results": results}
        if int(backlog_before.get("search_vectors") or 0) <= 0:
            results["search_vectors"] = {
                "updated": 0,
                "rounds": 0,
                "cancelled": False,
                "skipped": True,
                "stopped_reason": "backlog_empty_before_start",
            }
            current += 1
            if progress_callback is not None:
                progress_callback(current, total, "news search vectors already complete")
        else:
            aggregate: dict[str, Any] = {"updated": 0, "rounds": 0, "cancelled": False}
            while True:
                batch = refresh_news_search_vectors_backfill(
                    limit=batch_limit,
                    sources=sources,
                    start_date=start_date,
                    end_date=end_date,
                )
                _merge_batch_result(aggregate, batch, count_key="updated")
                if cancel_check is not None and cancel_check():
                    aggregate["cancelled"] = True
                    results["search_vectors"] = aggregate
                    return {"cancelled": True, "completed_steps": current, "results": results}
                if not run_until_empty or _batch_result_count(batch, "updated") == 0 or int(aggregate["rounds"]) >= rounds_limit:
                    break
            aggregate["stopped_reason"] = (
                "max_rounds" if int(aggregate["rounds"]) >= rounds_limit and _batch_result_count(aggregate.get("last_batch") or {}, "updated") > 0
                else "backlog_empty_or_single_run"
            )
            results["search_vectors"] = aggregate
            current += 1
            if progress_callback is not None:
                progress_callback(current, total, "news search vectors refreshed")

    if include_versions:
        if cancel_check is not None and cancel_check():
            return {"cancelled": True, "completed_steps": current, "results": results}
        if int(backlog_before.get("versions_sources") or 0) <= 0:
            results["versions_sources"] = {
                "processed": 0,
                "planned": 0,
                "rounds": 0,
                "cancelled": False,
                "skipped": True,
                "stopped_reason": "backlog_empty_before_start",
            }
            current += 1
            if progress_callback is not None:
                progress_callback(current, total, "news versions and source links already complete")
        else:
            aggregate = {"processed": 0, "planned": 0, "rounds": 0, "cancelled": False}
            while True:
                batch = backfill_news_versions_and_sources(
                    limit=batch_limit,
                    sources=sources,
                    start_date=start_date,
                    end_date=end_date,
                    cancel_check=cancel_check,
                )
                _merge_batch_result(aggregate, batch, count_key="processed")
                if batch.get("cancelled"):
                    results["versions_sources"] = aggregate
                    return {"cancelled": True, "completed_steps": current, "results": results}
                if not run_until_empty or _batch_result_count(batch, "processed") == 0 or int(aggregate["rounds"]) >= rounds_limit:
                    break
            aggregate["stopped_reason"] = (
                "max_rounds" if int(aggregate["rounds"]) >= rounds_limit and _batch_result_count(aggregate.get("last_batch") or {}, "processed") > 0
                else "backlog_empty_or_single_run"
            )
            results["versions_sources"] = aggregate
            current += 1
            if progress_callback is not None:
                progress_callback(current, total, "news versions and source links backfilled")

    if include_object_refs:
        if cancel_check is not None and cancel_check():
            return {"cancelled": True, "completed_steps": current, "results": results}
        if int(backlog_before.get("object_refs") or 0) <= 0:
            results["object_refs"] = {
                "processed": 0,
                "planned": 0,
                "raw_json_attempted": 0,
                "web_snapshot_attempted": 0,
                "rounds": 0,
                "cancelled": False,
                "skipped": True,
                "stopped_reason": "backlog_empty_before_start",
            }
            current += 1
            if progress_callback is not None:
                progress_callback(current, total, "news object refs already complete")
        else:
            aggregate = {
                "processed": 0,
                "planned": 0,
                "raw_json_attempted": 0,
                "web_snapshot_attempted": 0,
                "rounds": 0,
                "cancelled": False,
            }
            while True:
                batch = backfill_news_object_refs(
                    limit=batch_object_limit,
                    sources=sources,
                    start_date=start_date,
                    end_date=end_date,
                    include_raw_json=include_raw_json,
                    include_web_snapshot=include_web_snapshot,
                    workers=object_workers,
                    cancel_check=cancel_check,
                )
                _merge_batch_result(aggregate, batch, count_key="processed")
                if batch.get("cancelled"):
                    results["object_refs"] = aggregate
                    return {"cancelled": True, "completed_steps": current, "results": results}
                if not run_until_empty or _batch_result_count(batch, "processed") == 0 or int(aggregate["rounds"]) >= rounds_limit:
                    break
            aggregate["stopped_reason"] = (
                "max_rounds" if int(aggregate["rounds"]) >= rounds_limit and _batch_result_count(aggregate.get("last_batch") or {}, "processed") > 0
                else "backlog_empty_or_single_run"
            )
            results["object_refs"] = aggregate
            current += 1
            if progress_callback is not None:
                progress_callback(current, total, "news object refs backfilled")

    backlog_after = news_postprocess_backlog_audit(
        sources=sources,
        start_date=start_date,
        end_date=end_date,
        include_search_vectors=include_search_vectors,
        include_versions=include_versions,
        include_object_refs=include_object_refs,
        include_raw_json=include_raw_json,
        include_web_snapshot=include_web_snapshot,
    )

    return {
        "cancelled": False,
        "completed_steps": current,
        "total_steps": total,
        "sources": _normalize_sources(sources),
        "limit": batch_limit,
        "object_limit": batch_object_limit,
        "object_workers": max(1, int(object_workers or NEWS_POSTPROCESS_DEFAULT_OBJECT_WORKERS)),
        "run_until_empty": bool(run_until_empty),
        "max_rounds": rounds_limit,
        "backlog_before": backlog_before,
        "backlog_after": backlog_after,
        "results": results,
    }
