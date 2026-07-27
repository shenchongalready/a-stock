"""backfill 候选/单元规划 helpers（GFS-R2 拆分，逐字搬自 announcement_parser_service）。

group-key / 候选拉取 / sync-unit 构造 / parse-depth 解析——支撑 backfill 与
upgrade 的纯数据 helper，不触 parse 链。
"""
from __future__ import annotations

from src.services.ops.announcement_parser_parts.common import *  # noqa: F401,F403

def _announcement_group_key(
    *,
    ts_code: str | None,
    limit: int,
    task_run_id: int | None,
    parse_mode: str = "full",
    full_pdf_policy: str = "all",
    min_full_score: int = 70,
) -> str:
    code = str(ts_code or "all").strip().upper() or "all"
    run_scope = str(task_run_id) if task_run_id is not None else datetime.now().isoformat(timespec="microseconds")
    digest = hashlib.sha1(
        f"{code}|{int(limit)}|{run_scope}|{parse_mode}|{full_pdf_policy}|{int(min_full_score)}|v2".encode("utf-8")
    ).hexdigest()[:16]
    return f"announcement-insights:{code}:{int(limit)}:{digest}"


def _announcement_full_upgrade_group_key(
    *,
    limit: int,
    task_run_id: int | None,
    min_full_score: int,
    recent_days: int,
) -> str:
    run_scope = str(task_run_id) if task_run_id is not None else datetime.now().isoformat(timespec="microseconds")
    digest = hashlib.sha1(
        f"{int(limit)}|{int(min_full_score)}|{int(recent_days)}|{run_scope}|v1".encode("utf-8")
    ).hexdigest()[:16]
    return f"announcement-full-upgrade:{int(recent_days)}d:{int(min_full_score)}:{int(limit)}:{digest}"


def _list_high_value_light_announcement_candidates(
    *,
    limit: int,
    min_full_score: int,
    recent_days: int,
) -> list[dict[str, Any]]:
    with session_scope() as session:
        rows = session.execute(
            text(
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
                    a.news_type,
                    a.source_type,
                    a.language,
                    a.country,
                    a.source_confidence,
                    string_agg(DISTINCT sl.ts_code, ',') AS related_ts_codes,
                    string_agg(DISTINCT sl.stock_name, ',') AS stock_name,
                    ins.id AS insight_id,
                    ins.metrics AS insight_metrics,
                    ins.parsed_at AS insight_parsed_at,
                    COALESCE((ins.metrics->>'value_score')::int, 0) AS value_score
                FROM announcement_insights ins
                JOIN news_articles a ON a.id = ins.news_id
                LEFT JOIN news_stock_links sl ON sl.news_id = a.id
                WHERE a.source = 'cninfo'
                  AND COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
                  AND COALESCE(a.published_at, ins.parsed_at, a.created_at) >= now() - (:recent_days * INTERVAL '1 day')
                  AND COALESCE(ins.metrics->>'parse_depth', '') = 'light'
                  AND COALESCE((ins.metrics->>'value_score')::int, 0) >= :min_full_score
                  AND COALESCE(ins.metrics->>'pdf_url', a.url, '') <> ''
                GROUP BY a.id, ins.id
                ORDER BY COALESCE((ins.metrics->>'value_score')::int, 0) DESC,
                         COALESCE(a.published_at, ins.parsed_at, a.created_at) DESC,
                         a.id DESC
                LIMIT :limit
                """
            ),
            {
                "limit": int(limit),
                "min_full_score": int(min_full_score),
                "recent_days": int(recent_days),
            },
        ).mappings().all()
    return [dict(row) for row in rows]


def _announcement_full_upgrade_units(*, group_key: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for row in rows:
        news_id = row.get("postgres_news_id") or row.get("id")
        if news_id is None:
            continue
        news = _candidate_news(row)
        units.append(
            {
                "dataset": "announcement_full_upgrade",
                "provider": "cninfo",
                "entity_type": "news_article",
                "entity_id": str(news_id),
                "window_start": _date_value(row.get("published_at")),
                "window_end": _date_value(row.get("published_at")),
                "max_attempts": 2,
                "idempotency_key": f"{group_key}:news:{news_id}",
                "metadata": {
                    "news_id": news_id,
                    "title": row.get("title"),
                    "url": row.get("url"),
                    "value_score": row.get("value_score"),
                    "candidate": row,
                    "news": news,
                },
            }
        )
    return units


def _announcement_units(*, group_key: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for row in rows:
        news_id = row.get("postgres_news_id") or row.get("id")
        if news_id is None:
            continue
        published = _date_value(row.get("published_at"))
        entity_id = str(news_id)
        units.append(
            {
                "dataset": "announcement_insights",
                "provider": "cninfo",
                "entity_type": "news",
                "entity_id": entity_id,
                "window_start": published,
                "window_end": published,
                "max_attempts": 3,
                "idempotency_key": f"{group_key}:news:{entity_id}",
                "metadata": {
                    "news_id": row.get("id"),
                    "postgres_news_id": row.get("postgres_news_id"),
                    "ts_code": row.get("related_ts_codes") or row.get("ts_code"),
                    "title": row.get("title"),
                    "url": row.get("url"),
                    "news": row,
                },
            }
        )
    return units


def _list_report_announcement_candidates(ts_code: str, *, days: int, limit: int) -> list[dict[str, Any]]:
    if not ts_code:
        return []
    with session_scope() as session:
        rows = session.execute(
            text(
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
                    a.news_type,
                    a.source_type,
                    a.language,
                    a.country,
                    a.source_confidence,
                    string_agg(DISTINCT sl.ts_code, ',') AS related_ts_codes,
                    string_agg(DISTINCT sl.stock_name, ',') AS stock_name,
                    ins.id AS insight_id,
                    ins.metrics AS insight_metrics,
                    ins.parsed_at AS insight_parsed_at
                FROM news_articles a
                JOIN news_stock_links sl ON sl.news_id = a.id
                LEFT JOIN announcement_insights ins ON ins.news_id = a.id
                WHERE a.source = 'cninfo'
                  AND sl.ts_code = :ts_code
                  AND COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
                  AND COALESCE(a.published_at, a.created_at) >= now() - (:days * INTERVAL '1 day')
                  AND (
                    ins.id IS NULL
                    OR COALESCE(ins.metrics->>'parse_depth', '') IN ('', 'light', 'metadata_only')
                    OR COALESCE(ins.metrics->>'parse_status', '') IN (
                        'metadata_only', 'download_failed', 'parse_failed',
                        'parser_unavailable', 'empty_text', 'no_pdf_url'
                    )
                  )
                GROUP BY a.id, ins.id
                ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC
                LIMIT :limit
                """
            ),
            {"ts_code": ts_code.upper(), "days": int(days), "limit": int(limit)},
        ).mappings().all()
    return [dict(row) for row in rows]


def _candidate_news(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("postgres_news_id") or row.get("id"),
        "postgres_news_id": row.get("postgres_news_id"),
        "legacy_news_id": row.get("legacy_news_id") or row.get("id"),
        "title": row.get("title"),
        "summary": row.get("summary"),
        "content": row.get("content"),
        "source": row.get("source"),
        "url": row.get("url"),
        "published_at": row.get("published_at"),
        "news_type": row.get("news_type"),
        "source_type": row.get("source_type"),
        "language": row.get("language"),
        "country": row.get("country"),
        "source_confidence": row.get("source_confidence"),
        "related_ts_codes": row.get("related_ts_codes"),
        "stock_name": row.get("stock_name"),
    }


def _candidate_summary(
    row: dict[str, Any],
    *,
    reason: str,
    value_score: int | None = None,
    value_tier: Any = None,
) -> dict[str, Any]:
    return {
        "news_id": row.get("postgres_news_id") or row.get("id"),
        "title": row.get("title"),
        "published_at": row.get("published_at"),
        "reason": reason,
        "value_score": value_score,
        "value_tier": value_tier,
    }



def _resolve_parse_depth(
    *,
    parse_mode: str,
    full_pdf_policy: str,
    value_score: int,
    min_full_score: int,
) -> str:
    mode = str(parse_mode or "full").strip().lower()
    policy = str(full_pdf_policy or "all").strip().lower()
    if mode in {"light", "metadata_only"} or policy == "none":
        return "light"
    if mode == "full" or policy == "all":
        return "full"
    if mode == "light_first" and policy == "high_value_only":
        return "full" if int(value_score) >= int(min_full_score) else "light"
    return "light"


def _is_light_only_backfill(*, parse_mode: str, full_pdf_policy: str) -> bool:
    mode = str(parse_mode or "").strip().lower()
    policy = str(full_pdf_policy or "").strip().lower()
    return mode in {"light", "metadata_only"} or policy == "none"



__all__ = [
    "_announcement_group_key", "_announcement_full_upgrade_group_key",
    "_list_high_value_light_announcement_candidates", "_announcement_full_upgrade_units",
    "_announcement_units", "_list_report_announcement_candidates", "_candidate_news",
    "_candidate_summary", "_resolve_parse_depth", "_is_light_only_backfill",
]
