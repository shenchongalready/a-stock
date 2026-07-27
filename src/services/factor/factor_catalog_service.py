from __future__ import annotations

from statistics import mean
from typing import Any, Callable

from src.quant.factors import list_factors
from src.services.factor.factor_validation_identity import (
    CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    canonical_factor_validation_cache_key,
)
from src.utils.coercion import to_float


IC_HORIZON_DAYS = 20
IC_WINDOW_DAYS = 365
IC_QUANTILES = 5
IC_MIN_SAMPLES = 20


def build_factor_catalog(
    store: Any,
    *,
    query_version: str,
    factor_loader: Callable[..., list[Any]] = list_factors,
    zoo: str | None = None,
    guard_status: str | None = None,
    limit: int = 500,
    offset: int = 0,
) -> dict[str, Any]:
    # Retain the argument for caller compatibility. Public catalog IC has one
    # scientific identity regardless of the factor-zoo implementation version.
    _ = query_version
    rows = [factor.to_dict() for factor in factor_loader(zoo=zoo, guard_status=guard_status)]
    safe_limit = max(1, min(int(limit or 500), 1000))
    safe_offset = max(0, int(offset or 0))
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["zoo"]] = counts.get(row["zoo"], 0) + 1
    page = rows[safe_offset : safe_offset + safe_limit]
    ic_map = _factor_ic_map(store, [row["id"] for row in page])
    for row in page:
        _attach_ic(row, ic_map.get(row["id"]))
    return {
        "rows": page,
        "total": len(rows),
        "limit": safe_limit,
        "offset": safe_offset,
        "counts": counts,
        "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    }


def _factor_ic_map(store: Any, factor_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Batch-read persisted IC evidence; missing tables/data stay honest-empty."""
    ids = [str(factor_id) for factor_id in factor_ids if factor_id]
    if not ids:
        return {}
    logical_by_cache_key = {
        canonical_factor_validation_cache_key(factor_id): factor_id for factor_id in ids
    }
    try:
        rows = store.list_factor_validation_daily_stats_batch(
            factors=list(logical_by_cache_key),
            horizon_days=IC_HORIZON_DAYS,
            windows=[IC_WINDOW_DAYS],
            quantiles=IC_QUANTILES,
            min_samples_per_date=IC_MIN_SAMPLES,
        )
    except Exception:  # noqa: BLE001 - catalog must survive missing validation cache
        return {}
    by_factor: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        cache_key = str(row.get("factor") or "")
        logical_factor = logical_by_cache_key.get(cache_key)
        if logical_factor is None:
            continue
        if str(row.get("query_version") or "") != CANONICAL_FACTOR_VALIDATION_QUERY_VERSION:
            continue
        by_factor.setdefault(logical_factor, []).append(row)
    out: dict[str, dict[str, Any]] = {}
    for factor_id, factor_rows in by_factor.items():
        rank_ics = [value for value in (to_float(row.get("rank_ic")) for row in factor_rows) if value is not None]
        if not rank_ics:
            continue
        as_of = max((row.get("trade_date") for row in factor_rows if row.get("trade_date")), default=None)
        out[factor_id] = {
            "mean_rank_ic": round(mean(rank_ics), 6),
            "positive_rank_ic_ratio": round(sum(1 for value in rank_ics if value > 0) / len(rank_ics), 4),
            "ic_as_of": as_of.isoformat() if hasattr(as_of, "isoformat") else (str(as_of) if as_of else None),
            "ic_horizon_days": IC_HORIZON_DAYS,
            "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
        }
    return out


def _attach_ic(row: dict[str, Any], ic: dict[str, Any] | None) -> None:
    if ic:
        row.update(ic)
        row["ic_available"] = True
        row["ic_note"] = "滚动前瞻验证、非实时"
        return
    row.update(
        {
            "mean_rank_ic": None,
            "positive_rank_ic_ratio": None,
            "ic_as_of": None,
            "ic_horizon_days": None,
            "query_version": None,
            "ic_available": False,
            "ic_note": "无验证数据",
        }
    )
