from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from src.infrastructure.cache import cache_key, get_or_set_json, set_json
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_val


EVENT_STUDY_SNAPSHOT_SCOPE = "global"
EVENT_STUDY_QUERY_VERSION = "v1"
EVENT_STUDY_REDIS_TTL_SECONDS = 300
MARKET_SIGNAL_SOURCES = (
    "ths_hot",
    "dragon_tiger",
    "eastmoney_fund_flow",
    "industry_fund_flow",
    "eastmoney_capital_layer",
)


def get_event_study_stat_snapshot(*, window_days: int = 365, force_refresh: bool = False) -> dict[str, Any]:
    bounded_days = max(1, min(int(window_days), 4000))
    if force_refresh:
        return refresh_event_study_stat_snapshot(window_days=bounded_days)
    return get_or_set_json(
        _redis_key(window_days=bounded_days),
        lambda: _load_snapshot(window_days=bounded_days) or refresh_event_study_stat_snapshot(window_days=bounded_days),
        ttl_seconds=EVENT_STUDY_REDIS_TTL_SECONDS,
    )


def refresh_event_study_stat_snapshot(
    *,
    window_days: int = 365,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    bounded_days = max(1, min(int(window_days), 4000))
    source_latest = _source_latest_date(window_days=bounded_days)
    horizon_counts = _horizon_counts(window_days=bounded_days)
    dimensions = {
        "overall": _overall_stats(window_days=bounded_days),
        "event_type": _dimension_stats("event_type", window_days=bounded_days),
        "source": _dimension_stats("source", window_days=bounded_days),
        "market_signal_source": _dimension_stats("market_signal_source", window_days=bounded_days),
        "announcement_type": _dimension_stats("announcement_type", window_days=bounded_days),
    }
    sample_count = sum(int(row.get("sample_count") or 0) for row in horizon_counts)
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_latest_date": source_latest.isoformat() if source_latest else None,
        "query_version": EVENT_STUDY_QUERY_VERSION,
        "snapshot_scope": EVENT_STUDY_SNAPSHOT_SCOPE,
        "window_days": bounded_days,
        "sample_count": sample_count,
        "horizon_counts": horizon_counts,
        "summary": _summary(dimensions),
        "dimensions": dimensions,
    }
    if checkpoint is not None:
        checkpoint("event_postmarket.study.before_persist")
    _save_snapshot(result, source_latest_date=source_latest, sample_count=sample_count)
    response = {
        **result,
        "query_mode": "event_study_live_aggregate",
        "snapshot": {
            "snapshot_hit": False,
            "scope": EVENT_STUDY_SNAPSHOT_SCOPE,
            "query_version": EVENT_STUDY_QUERY_VERSION,
            "window_days": bounded_days,
            "generated_at": result["generated_at"],
            "source_latest_date": result["source_latest_date"],
            "sample_count": sample_count,
        },
    }
    if checkpoint is not None:
        checkpoint("event_postmarket.study.before_cache_write")
    set_json(_redis_key(window_days=bounded_days), response, ttl_seconds=EVENT_STUDY_REDIS_TTL_SECONDS)
    return response


def _redis_key(*, window_days: int) -> str:
    return cache_key("event_study_stat_snapshot", EVENT_STUDY_SNAPSHOT_SCOPE, EVENT_STUDY_QUERY_VERSION, f"{int(window_days)}d")


def _source_latest_date(*, window_days: int) -> date | None:
    if not _table_exists("ts_event_returns"):
        return None
    value = fetch_val(
        """
        SELECT MAX(event_time)::date
        FROM ts_event_returns
        WHERE event_time >= now() - (CAST(:window_days AS integer) * INTERVAL '1 day')
        """,
        {"window_days": int(window_days)},
    )
    return value if isinstance(value, date) else None


def _horizon_counts(*, window_days: int) -> list[dict[str, Any]]:
    rows = _rows(
        """
        SELECT horizon_days, COUNT(return_pct) AS sample_count
        FROM ts_event_returns
        WHERE event_time >= now() - (CAST(:window_days AS integer) * INTERVAL '1 day')
        GROUP BY horizon_days
        ORDER BY horizon_days
        """,
        {"window_days": int(window_days)},
    )
    return [{"horizon_days": int(row["horizon_days"]), "sample_count": int(row["sample_count"] or 0)} for row in rows]


def _overall_stats(*, window_days: int) -> list[dict[str, Any]]:
    return _stats_rows(
        """
        SELECT 'overall' AS dimension, 'all' AS dimension_key, '全部事件' AS dimension_label,
               b.horizon_days,
               COUNT(b.return_pct) AS sample_count,
               AVG(b.return_pct) AS avg_return_pct,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY b.return_pct) AS median_return_pct,
               AVG(CASE WHEN b.return_pct > 0 THEN 1.0 ELSE 0.0 END) AS positive_ratio,
               AVG(CASE WHEN b.return_pct < 0 THEN 1.0 ELSE 0.0 END) AS negative_ratio,
               AVG(CASE WHEN b.verdict IN ('confirmed', 'price_reacted') THEN 1.0 ELSE 0.0 END) AS validation_success_ratio,
               COUNT(*) FILTER (WHERE b.impact_direction IN ('positive', 'negative') AND b.return_pct IS NOT NULL) AS directional_sample_count,
               AVG(CASE
                    WHEN b.impact_direction = 'positive' AND b.return_pct > 0 THEN 1.0
                    WHEN b.impact_direction = 'negative' AND b.return_pct < 0 THEN 1.0
                    WHEN b.impact_direction IN ('positive', 'negative') AND b.return_pct IS NOT NULL THEN 0.0
                    ELSE NULL
               END) AS directional_win_rate
        FROM base b
        WHERE b.return_pct IS NOT NULL
        GROUP BY b.horizon_days
        ORDER BY b.horizon_days
        """,
        window_days=window_days,
    )


def _dimension_stats(dimension: str, *, window_days: int) -> list[dict[str, Any]]:
    if dimension == "event_type":
        dimension_cte = """
        SELECT DISTINCT event_id, ts_code, event_time, event_type AS dimension_key, event_type AS dimension_label
        FROM base
        """
    elif dimension == "source":
        dimension_cte = """
        SELECT DISTINCT b.event_id, b.ts_code, b.event_time,
               COALESCE(l.source, 'unknown') AS dimension_key,
               COALESCE(l.source, 'unknown') AS dimension_label
        FROM base b
        LEFT JOIN event_source_links l ON l.event_id = b.event_id
        """
    elif dimension == "market_signal_source":
        dimension_cte = """
        SELECT DISTINCT b.event_id, b.ts_code, b.event_time,
               l.source AS dimension_key,
               l.source AS dimension_label
        FROM base b
        JOIN event_source_links l ON l.event_id = b.event_id
        WHERE l.source = ANY(:market_signal_sources)
        """
    elif dimension == "announcement_type":
        dimension_cte = """
        SELECT DISTINCT b.event_id, b.ts_code, b.event_time,
               COALESCE(ai.announcement_type, 'unknown') AS dimension_key,
               COALESCE(ai.announcement_type, 'unknown') AS dimension_label
        FROM base b
        JOIN event_source_links l ON l.event_id = b.event_id
        JOIN announcement_insights ai
          ON (
            (ai.news_id IS NOT NULL AND ai.news_id = l.news_id)
            OR (ai.legacy_news_id IS NOT NULL AND ai.legacy_news_id = l.legacy_news_id)
          )
        WHERE ai.announcement_type IS NOT NULL
        """
    else:
        raise ValueError(f"unsupported dimension: {dimension}")

    return _stats_rows(
        f"""
        , dim AS (
            {dimension_cte}
        )
        SELECT :dimension AS dimension,
               dim.dimension_key,
               dim.dimension_label,
               b.horizon_days,
               COUNT(b.return_pct) AS sample_count,
               AVG(b.return_pct) AS avg_return_pct,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY b.return_pct) AS median_return_pct,
               AVG(CASE WHEN b.return_pct > 0 THEN 1.0 ELSE 0.0 END) AS positive_ratio,
               AVG(CASE WHEN b.return_pct < 0 THEN 1.0 ELSE 0.0 END) AS negative_ratio,
               AVG(CASE WHEN b.verdict IN ('confirmed', 'price_reacted') THEN 1.0 ELSE 0.0 END) AS validation_success_ratio,
               COUNT(*) FILTER (WHERE b.impact_direction IN ('positive', 'negative') AND b.return_pct IS NOT NULL) AS directional_sample_count,
               AVG(CASE
                    WHEN b.impact_direction = 'positive' AND b.return_pct > 0 THEN 1.0
                    WHEN b.impact_direction = 'negative' AND b.return_pct < 0 THEN 1.0
                    WHEN b.impact_direction IN ('positive', 'negative') AND b.return_pct IS NOT NULL THEN 0.0
                    ELSE NULL
               END) AS directional_win_rate
        FROM base b
        JOIN dim
          ON dim.event_id = b.event_id
         AND dim.ts_code = b.ts_code
         AND dim.event_time = b.event_time
        WHERE b.return_pct IS NOT NULL
        GROUP BY dim.dimension_key, dim.dimension_label, b.horizon_days
        HAVING COUNT(b.return_pct) > 0
        ORDER BY COUNT(b.return_pct) DESC, dim.dimension_key, b.horizon_days
        LIMIT 300
        """,
        window_days=window_days,
        extra_params={"dimension": dimension, "market_signal_sources": list(MARKET_SIGNAL_SOURCES)},
    )


def _stats_rows(sql: str, *, window_days: int, extra_params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    params = {"window_days": int(window_days), **(extra_params or {})}
    rows = _rows(_base_cte() + sql, params)
    return [_normalize_stat_row(row) for row in rows]


def _base_cte() -> str:
    return """
    WITH impact AS (
        SELECT DISTINCT ON (event_id, ts_code)
               event_id, ts_code, impact_direction, impact_level, final_confidence
        FROM event_stock_impacts
        ORDER BY event_id, ts_code, final_confidence DESC NULLS LAST, id DESC
    ),
    base AS (
        SELECT er.event_id,
               er.ts_code,
               er.event_time,
               er.horizon_days,
               er.return_pct::double precision AS return_pct,
               er.volume_change_pct::double precision AS volume_change_pct,
               er.verdict,
               COALESCE(e.event_type, 'unknown') AS event_type,
               COALESCE(e.polarity, 'unknown') AS polarity,
               COALESCE(i.impact_direction, 'unknown') AS impact_direction,
               COALESCE(i.impact_level, 'unknown') AS impact_level
        FROM ts_event_returns er
        LEFT JOIN event_records e ON e.event_id = er.event_id
        LEFT JOIN impact i ON i.event_id = er.event_id AND i.ts_code = er.ts_code
        WHERE er.event_time >= now() - (CAST(:window_days AS integer) * INTERVAL '1 day')
    )
    """


def _summary(dimensions: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    source_rows = dimensions.get("source") or []
    event_rows = dimensions.get("event_type") or []
    signal_rows = dimensions.get("market_signal_source") or []
    return {
        "top_sources_t1": _top_by_sample(source_rows, horizon_days=1),
        "top_event_types_t1": _top_by_sample(event_rows, horizon_days=1),
        "market_signal_sources_t1": _top_by_sample(signal_rows, horizon_days=1),
    }


def _top_by_sample(rows: list[dict[str, Any]], *, horizon_days: int, limit: int = 8) -> list[dict[str, Any]]:
    filtered = [row for row in rows if int(row.get("horizon_days") or 0) == int(horizon_days)]
    filtered.sort(key=lambda row: int(row.get("sample_count") or 0), reverse=True)
    return filtered[:limit]


def _normalize_stat_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "dimension": str(row.get("dimension") or ""),
        "dimension_key": str(row.get("dimension_key") or "unknown"),
        "dimension_label": str(row.get("dimension_label") or row.get("dimension_key") or "unknown"),
        "horizon_days": int(row.get("horizon_days") or 0),
        "sample_count": int(row.get("sample_count") or 0),
        "avg_return_pct": _round(row.get("avg_return_pct")),
        "median_return_pct": _round(row.get("median_return_pct")),
        "positive_ratio": _round(row.get("positive_ratio")),
        "negative_ratio": _round(row.get("negative_ratio")),
        "validation_success_ratio": _round(row.get("validation_success_ratio")),
        "directional_sample_count": int(row.get("directional_sample_count") or 0),
        "directional_win_rate": _round(row.get("directional_win_rate")),
    }


def _load_snapshot(*, window_days: int) -> dict[str, Any] | None:
    if not _snapshot_table_exists():
        return None
    row = fetch_one(
        """
        SELECT source_latest_date, sample_count, horizon_counts, summary,
               snapshot, generated_at
        FROM event_study_stat_snapshots
        WHERE snapshot_scope = :scope
          AND query_version = :query_version
          AND window_days = :window_days
        """,
        {
            "scope": EVENT_STUDY_SNAPSHOT_SCOPE,
            "query_version": EVENT_STUDY_QUERY_VERSION,
            "window_days": int(window_days),
        },
    )
    if not row or not isinstance(row.get("snapshot"), dict):
        return None
    snapshot = dict(row["snapshot"])
    generated_at = row.get("generated_at")
    source_latest = row.get("source_latest_date")
    snapshot.update(
        {
            "query_mode": "event_study_stat_snapshot",
            "snapshot": {
                "snapshot_hit": True,
                "scope": EVENT_STUDY_SNAPSHOT_SCOPE,
                "query_version": EVENT_STUDY_QUERY_VERSION,
                "window_days": int(window_days),
                "generated_at": generated_at.isoformat() if hasattr(generated_at, "isoformat") else str(generated_at) if generated_at else None,
                "source_latest_date": source_latest.isoformat() if isinstance(source_latest, date) else str(source_latest) if source_latest else None,
                "sample_count": int(row.get("sample_count") or 0),
            },
        }
    )
    return snapshot


def _save_snapshot(result: dict[str, Any], *, source_latest_date: date | None, sample_count: int) -> None:
    if not _snapshot_table_exists():
        return
    execute(
        """
        INSERT INTO event_study_stat_snapshots (
            snapshot_scope, query_version, window_days, source_latest_date,
            sample_count, horizon_counts, summary, snapshot, generated_at
        )
        VALUES (
            :scope, :query_version, :window_days, :source_latest_date,
            :sample_count, CAST(:horizon_counts AS jsonb), CAST(:summary AS jsonb),
            CAST(:snapshot AS jsonb), now()
        )
        ON CONFLICT (snapshot_scope, query_version, window_days)
        DO UPDATE SET
            source_latest_date = EXCLUDED.source_latest_date,
            sample_count = EXCLUDED.sample_count,
            horizon_counts = EXCLUDED.horizon_counts,
            summary = EXCLUDED.summary,
            snapshot = EXCLUDED.snapshot,
            generated_at = now()
        """,
        {
            "scope": EVENT_STUDY_SNAPSHOT_SCOPE,
            "query_version": EVENT_STUDY_QUERY_VERSION,
            "window_days": int(result.get("window_days") or 365),
            "source_latest_date": source_latest_date,
            "sample_count": int(sample_count),
            "horizon_counts": json.dumps(result.get("horizon_counts") or [], ensure_ascii=False, default=str),
            "summary": json.dumps(result.get("summary") or {}, ensure_ascii=False, default=str),
            "snapshot": json.dumps(result, ensure_ascii=False, default=str),
        },
    )


def _rows(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return fetch_all(sql, params or {})


def _table_exists(table_name: str) -> bool:
    try:
        return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))
    except Exception:
        return False


def _snapshot_table_exists() -> bool:
    return _table_exists("event_study_stat_snapshots")


def _round(value: Any, digits: int = 6) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        value = float(value)
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None
