"""Compact research summaries for historical as-of factor snapshots."""
from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import mean
from typing import Any

from src.config import scoring_constants as scoring
from src.infrastructure.postgres import fetch_all, fetch_one
from src.repositories.timescale_store import TimescaleHistoricalStore


FACTOR_HISTORY_SUMMARY_SOURCE = "factor_history_asof"
FACTOR_HISTORY_SUMMARY_QUERY_VERSION = "factor_history_summary_v1"
FACTOR_HISTORY_SUMMARY_FACTORS = (
    "composite_score_pit4",  # 治理①改名:B 路径 4 维(消 A 路径同名双义)
    "valuation",
    "liquidity",
    "momentum_20d",
    "momentum_60d",
    "momentum",
    "data_quality",
)

_STORE = TimescaleHistoricalStore()


def get_factor_history_summary(
    *,
    ts_code: str,
    as_of: date | None = None,
    factors: list[str] | None = None,
    windows: tuple[int, ...] = (365, 1095),
    horizon_days: int = 20,
    quantiles: int = 5,
    min_samples_per_date: int = 50,
    force_refresh: bool = False,
    compute_effectiveness_on_miss: bool = True,
) -> dict[str, Any]:
    """Return compact, report-ready factor history evidence for one stock.

    The service consumes the already materialized `factor_history_asof` panel.
    It intentionally returns current position, percentile and aggregated
    effectiveness summaries instead of raw historical rows.
    """
    code = str(ts_code or "").strip().upper()
    selected_factors = _normalize_factors(factors)
    selected_windows = _normalize_windows(windows)
    bounded_horizon = max(1, min(int(horizon_days or 20), 120))
    bounded_quantiles = max(2, min(int(quantiles or 5), 10))
    bounded_min_samples = max(2, min(int(min_samples_per_date or 50), 1000))

    latest_date = _latest_factor_date(code, as_of=as_of, factors=selected_factors)
    if latest_date is None:
        return _empty_summary(
            ts_code=code,
            as_of=as_of,
            factors=selected_factors,
            windows=selected_windows,
            horizon_days=bounded_horizon,
            reason="no factor_history_asof rows",
        )

    current_rows = _current_factor_rows(code, factor_date=latest_date, factors=selected_factors)
    current_by_factor = {str(row["factor_name"]): row for row in current_rows}
    market_rows = _market_percentiles(
        factor_date=latest_date,
        current_by_factor=current_by_factor,
    )
    own_rows = _own_history_stats(
        ts_code=code,
        latest_date=latest_date,
        windows=selected_windows,
        current_by_factor=current_by_factor,
    )

    # GET compatibility parameters ``force_refresh`` and
    # ``compute_effectiveness_on_miss`` are intentionally parse-only.  Refreshing or
    # computing validation evidence belongs to the asynchronous factor pipeline.
    prefetched_effectiveness = _prefetch_effectiveness_rows(
        factors=selected_factors,
        horizon_days=bounded_horizon,
        windows=selected_windows,
        quantiles=bounded_quantiles,
        min_samples_per_date=bounded_min_samples,
    )
    items: list[dict[str, Any]] = []
    for factor_name in selected_factors:
        current = current_by_factor.get(factor_name)
        if not current:
            items.append(
                {
                    "factor_name": factor_name,
                    "available": False,
                    "current_value": None,
                    "factor_date": latest_date.isoformat(),
                    "market_sample_count": 0,
                    "market_percentile": None,
                    "own_history": {},
                    "effectiveness": {},
                    "data_quality": {"status": "missing_current_factor"},
                }
            )
            continue
        effectiveness = {
            f"{window}d": _factor_effectiveness(
                factor_name=factor_name,
                horizon_days=bounded_horizon,
                window_days=window,
                quantiles=bounded_quantiles,
                min_samples_per_date=bounded_min_samples,
                force_refresh=False,
                compute_on_miss=False,
                prefetched_rows=prefetched_effectiveness.get((_cache_key(factor_name), window), []),
            )
            for window in selected_windows
        }
        items.append(
            {
                "factor_name": factor_name,
                "available": True,
                "current_value": _round(current.get("factor_value"), 4),
                "factor_date": _date_text(current.get("factor_date")),
                "market_sample_count": int(market_rows.get(factor_name, {}).get("sample_count") or 0),
                "market_percentile": _round(market_rows.get(factor_name, {}).get("percentile"), 4),
                "own_history": {
                    f"{window}d": own_rows.get((factor_name, window), _empty_window_stats())
                    for window in selected_windows
                },
                "effectiveness": effectiveness,
                "data_quality": {
                    "status": "ok",
                    "source": FACTOR_HISTORY_SUMMARY_SOURCE,
                    "metadata_version": (current.get("metadata") or {}).get("version")
                    if isinstance(current.get("metadata"), dict)
                    else None,
                },
            }
        )

    available = [item for item in items if item.get("available")]
    missing = [item["factor_name"] for item in items if not item.get("available")]
    return {
        "query_version": FACTOR_HISTORY_SUMMARY_QUERY_VERSION,
        "source": FACTOR_HISTORY_SUMMARY_SOURCE,
        "ts_code": code,
        "as_of_date": as_of.isoformat() if as_of else None,
        "latest_factor_date": latest_date.isoformat(),
        "horizon_days": bounded_horizon,
        "windows": [f"{window}d" for window in selected_windows],
        "factor_count": len(items),
        "factors": items,
        "summary": {
            "available_count": len(available),
            "missing_factors": missing,
            "top_current_factors": _top_current_factors(items),
            "effective_positive_factors": _effective_factors(items, positive=True),
            "effective_negative_factors": _effective_factors(items, positive=False),
            "confidence": _summary_confidence(items),
        },
    }


def _latest_factor_date(ts_code: str, *, as_of: date | None, factors: list[str]) -> date | None:
    row = fetch_one(
        """
        SELECT MAX(factor_date) AS latest_date
        FROM ts_factor_snapshots
        WHERE ts_code = :ts_code
          AND source = :source
          AND factor_name = ANY(:factors)
          AND (CAST(:as_of AS date) IS NULL OR factor_date <= CAST(:as_of AS date))
        """,
        {
            "ts_code": ts_code,
            "source": FACTOR_HISTORY_SUMMARY_SOURCE,
            "factors": factors,
            "as_of": as_of,
        },
    ) or {}
    value = row.get("latest_date")
    return value if isinstance(value, date) else None


def _current_factor_rows(ts_code: str, *, factor_date: date, factors: list[str]) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT factor_name, factor_date, factor_value::double precision AS factor_value, metadata
        FROM ts_factor_snapshots
        WHERE ts_code = :ts_code
          AND source = :source
          AND factor_date = :factor_date
          AND factor_name = ANY(:factors)
        ORDER BY factor_name
        """,
        {
            "ts_code": ts_code,
            "source": FACTOR_HISTORY_SUMMARY_SOURCE,
            "factor_date": factor_date,
            "factors": factors,
        },
    )


def _market_percentiles(
    *,
    factor_date: date,
    current_by_factor: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    factors = list(current_by_factor.keys())
    if not factors:
        return {}
    rows = fetch_all(
        """
        WITH current_values AS (
            SELECT key AS factor_name, value::double precision AS current_value
            FROM jsonb_each_text(CAST(:current_values AS jsonb))
        )
        SELECT
            f.factor_name,
            COUNT(*)::integer AS sample_count,
            CASE
                WHEN COUNT(*) > 0 THEN
                    SUM(CASE WHEN f.factor_value::double precision <= c.current_value THEN 1 ELSE 0 END)::double precision
                    / COUNT(*)::double precision
            END AS percentile
        FROM ts_factor_snapshots f
        JOIN current_values c ON c.factor_name = f.factor_name
        WHERE f.source = :source
          AND f.factor_date = :factor_date
          AND f.factor_name = ANY(:factors)
          AND f.factor_value IS NOT NULL
        GROUP BY f.factor_name
        """,
        {
            "current_values": _json_factor_values(current_by_factor),
            "source": FACTOR_HISTORY_SUMMARY_SOURCE,
            "factor_date": factor_date,
            "factors": factors,
        },
    )
    return {str(row["factor_name"]): dict(row) for row in rows}


def _own_history_stats(
    *,
    ts_code: str,
    latest_date: date,
    windows: list[int],
    current_by_factor: dict[str, dict[str, Any]],
) -> dict[tuple[str, int], dict[str, Any]]:
    factors = list(current_by_factor.keys())
    if not factors:
        return {}
    start_date = latest_date - timedelta(days=max(windows))
    rows = fetch_all(
        """
        WITH window_defs(window_days) AS (
            SELECT unnest(CAST(:windows AS integer[]))
        ),
        current_values AS (
            SELECT key AS factor_name, value::double precision AS current_value
            FROM jsonb_each_text(CAST(:current_values AS jsonb))
        )
        SELECT
            f.factor_name,
            w.window_days,
            COUNT(*)::integer AS sample_count,
            MIN(f.factor_value::double precision) AS min_value,
            MAX(f.factor_value::double precision) AS max_value,
            AVG(f.factor_value::double precision) AS avg_value,
            SUM(
                CASE WHEN f.factor_value::double precision <= c.current_value THEN 1 ELSE 0 END
            )::double precision / NULLIF(COUNT(*)::double precision, 0) AS percentile
        FROM ts_factor_snapshots f
        JOIN current_values c ON c.factor_name = f.factor_name
        JOIN window_defs w ON f.factor_date >= (
            CAST(:latest_date AS date) - (w.window_days::text || ' days')::interval
        )::date
        WHERE f.ts_code = :ts_code
          AND f.source = :source
          AND f.factor_date BETWEEN :start_date AND :latest_date
          AND f.factor_name = ANY(:factors)
          AND f.factor_value IS NOT NULL
        GROUP BY f.factor_name, w.window_days
        """,
        {
            "ts_code": ts_code,
            "source": FACTOR_HISTORY_SUMMARY_SOURCE,
            "latest_date": latest_date,
            "start_date": start_date,
            "windows": windows,
            "factors": factors,
            "current_values": _json_factor_values(current_by_factor),
        },
    )
    result: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        result[(str(row["factor_name"]), int(row["window_days"]))] = {
            "sample_count": int(row.get("sample_count") or 0),
            "percentile": _round(row.get("percentile"), 4),
            "min": _round(row.get("min_value"), 4),
            "max": _round(row.get("max_value"), 4),
            "avg": _round(row.get("avg_value"), 4),
        }
    return result


def _prefetch_effectiveness_rows(
    *,
    factors: list[str],
    horizon_days: int,
    windows: list[int],
    quantiles: int,
    min_samples_per_date: int,
) -> dict[tuple[str, int], list[dict[str, Any]]]:
    """One batched cache read for every (factor, window) effectiveness series, grouped by
    ``(cache_key, window_days)``. Replaces the per-(factor, window) reads on the report
    path; each group is byte-identical to the single-read result for that pair (the
    ``factor``/``window_days`` discriminators are stripped to match the per-call row shape)."""
    cache_keys = [_cache_key(factor) for factor in factors]
    rows = _STORE.list_factor_validation_daily_stats_batch(
        factors=cache_keys,
        horizon_days=horizon_days,
        windows=windows,
        quantiles=quantiles,
        min_samples_per_date=min_samples_per_date,
    )
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in rows:
        key = (str(row.get("factor")), int(row.get("window_days")))
        grouped.setdefault(key, []).append(
            {k: v for k, v in row.items() if k not in ("factor", "window_days")}
        )
    return grouped


def _factor_effectiveness(
    *,
    factor_name: str,
    horizon_days: int,
    window_days: int,
    quantiles: int,
    min_samples_per_date: int,
    force_refresh: bool,
    compute_on_miss: bool,
    prefetched_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    cache_key = _cache_key(factor_name)
    # The helper remains callable by existing internal tests/callers, but the flags no
    # longer authorize heavy validation from a read path.
    del force_refresh, compute_on_miss
    if prefetched_rows is not None:
        rows = prefetched_rows
    else:
        rows = _STORE.list_factor_validation_daily_stats(
            factor=cache_key,
            horizon_days=horizon_days,
            window_days=window_days,
            quantiles=quantiles,
            min_samples_per_date=min_samples_per_date,
        )
    cache_hit = bool(rows)
    if not rows:
        return _summarize_effectiveness(
            factor_name=factor_name,
            rows=[],
            cache_hit=False,
            error="effectiveness cache miss; report path does not run heavy validation",
        )
    return _summarize_effectiveness(
        factor_name=factor_name,
        rows=rows,
        cache_hit=cache_hit,
        error=None,
    )


def _summarize_effectiveness(
    *,
    factor_name: str,
    rows: list[dict[str, Any]],
    cache_hit: bool,
    error: str | None,
) -> dict[str, Any]:
    rank_ics = [_to_float(row.get("rank_ic")) for row in rows]
    rank_ics = [value for value in rank_ics if value is not None]
    ics = [_to_float(row.get("ic")) for row in rows]
    ics = [value for value in ics if value is not None]
    spreads: list[float] = []
    top_returns: list[float] = []
    bottom_returns: list[float] = []
    samples: list[int] = []
    for row in rows:
        top = _to_float(row.get("top_return"))
        bottom = _to_float(row.get("bottom_return"))
        if top is not None:
            top_returns.append(top)
        if bottom is not None:
            bottom_returns.append(bottom)
        if top is not None and bottom is not None:
            spreads.append(top - bottom)
        samples.append(int(row.get("samples") or 0))

    avg_spread = mean(spreads) if spreads else None
    positive_ratio = (
        sum(1 for value in spreads if value > 0) / len(spreads)
        if spreads
        else None
    )
    return {
        "factor_name": factor_name,
        "day_count": len(rows),
        "sample_count": sum(samples),
        "avg_samples_per_day": _round(mean(samples), 2) if samples else None,
        "avg_ic": _round(mean(ics), 6) if ics else None,
        "avg_rank_ic": _round(mean(rank_ics), 6) if rank_ics else None,
        "avg_top_return": _round(mean(top_returns), 6) if top_returns else None,
        "avg_bottom_return": _round(mean(bottom_returns), 6) if bottom_returns else None,
        "avg_spread": _round(avg_spread, 6),
        "positive_spread_ratio": _round(positive_ratio, 4),
        "conclusion": _effectiveness_conclusion(avg_spread, positive_ratio, len(rows)),
        "cache_hit": cache_hit,
        "error": error,
    }


def _effectiveness_conclusion(avg_spread: float | None, positive_ratio: float | None, day_count: int) -> str:
    if day_count < scoring.FACTOR_HISTORY_EFFECTIVE_MIN_DAYS:
        return "样本不足"
    if avg_spread is None or positive_ratio is None:
        return "无有效价差"
    if avg_spread > scoring.FACTOR_HISTORY_SPREAD_EFFECTIVE_MIN and positive_ratio >= scoring.FACTOR_HISTORY_POSITIVE_RATIO_EFFECTIVE_MIN:
        return "历史有效"
    if avg_spread < scoring.FACTOR_HISTORY_SPREAD_REVERSE_MAX and positive_ratio <= scoring.FACTOR_HISTORY_POSITIVE_RATIO_REVERSE_MAX:
        return "历史反向"
    return "历史不稳定"


def _normalize_factors(factors: list[str] | None) -> list[str]:
    if not factors:
        return list(FACTOR_HISTORY_SUMMARY_FACTORS)
    valid = set(FACTOR_HISTORY_SUMMARY_FACTORS)
    selected: list[str] = []
    for item in factors:
        factor = str(item or "").strip()
        if factor and factor in valid and factor not in selected:
            selected.append(factor)
    return selected or list(FACTOR_HISTORY_SUMMARY_FACTORS)


def _normalize_windows(windows: tuple[int, ...] | list[int]) -> list[int]:
    selected: list[int] = []
    for window in windows or (365, 1095):
        bounded = max(30, min(int(window or 365), 3650))
        if bounded not in selected:
            selected.append(bounded)
    return selected or [365, 1095]


def _json_factor_values(current_by_factor: dict[str, dict[str, Any]]) -> str:
    import json

    payload = {
        factor: _to_float(row.get("factor_value"))
        for factor, row in current_by_factor.items()
        if _to_float(row.get("factor_value")) is not None
    }
    return json.dumps(payload, ensure_ascii=False)


def _cache_key(factor_name: str) -> str:
    return f"asof_{factor_name}"[:80]


def _empty_summary(
    *,
    ts_code: str,
    as_of: date | None,
    factors: list[str],
    windows: list[int],
    horizon_days: int,
    reason: str,
) -> dict[str, Any]:
    return {
        "query_version": FACTOR_HISTORY_SUMMARY_QUERY_VERSION,
        "source": FACTOR_HISTORY_SUMMARY_SOURCE,
        "ts_code": ts_code,
        "as_of_date": as_of.isoformat() if as_of else None,
        "latest_factor_date": None,
        "horizon_days": horizon_days,
        "windows": [f"{window}d" for window in windows],
        "factor_count": len(factors),
        "factors": [],
        "summary": {
            "available_count": 0,
            "missing_factors": factors,
            "top_current_factors": [],
            "effective_positive_factors": [],
            "effective_negative_factors": [],
            "confidence": "low",
            "reason": reason,
        },
    }


def _empty_window_stats() -> dict[str, Any]:
    return {"sample_count": 0, "percentile": None, "min": None, "max": None, "avg": None}


def _top_current_factors(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = [
        {
            "factor_name": item["factor_name"],
            "current_value": item.get("current_value"),
            "market_percentile": item.get("market_percentile"),
        }
        for item in items
        if item.get("available") and item.get("market_percentile") is not None
    ]
    return sorted(rows, key=lambda row: float(row["market_percentile"]), reverse=True)[:3]


def _effective_factors(items: list[dict[str, Any]], *, positive: bool) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in items:
        if not item.get("available"):
            continue
        effect = (item.get("effectiveness") or {}).get("365d") or next(
            iter((item.get("effectiveness") or {}).values()),
            {},
        )
        spread = _to_float(effect.get("avg_spread"))
        if spread is None:
            continue
        if (positive and spread > 0) or (not positive and spread < 0):
            rows.append(
                {
                    "factor_name": item["factor_name"],
                    "avg_spread": _round(spread, 6),
                    "positive_spread_ratio": effect.get("positive_spread_ratio"),
                    "conclusion": effect.get("conclusion"),
                }
            )
    return sorted(rows, key=lambda row: abs(float(row["avg_spread"] or 0)), reverse=True)[:3]


def _summary_confidence(items: list[dict[str, Any]]) -> str:
    available = [item for item in items if item.get("available")]
    if len(available) < max(2, len(items) // 2):
        return "low"
    effective_days = 0
    for item in available:
        for effect in (item.get("effectiveness") or {}).values():
            effective_days += int(effect.get("day_count") or 0)
    if effective_days >= len(available) * 60:
        return "high"
    if effective_days >= len(available) * 20:
        return "medium"
    return "low"


def _to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        numeric = float(value)
    except Exception:
        return None
    if math.isnan(numeric) or math.isinf(numeric):
        return None
    return numeric


def _round(value: Any, digits: int = 4) -> float | None:
    numeric = _to_float(value)
    return round(numeric, digits) if numeric is not None else None


def _date_text(value: Any) -> str | None:
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10] if value else None
