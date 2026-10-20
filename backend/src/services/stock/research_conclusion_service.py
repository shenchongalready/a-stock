from __future__ import annotations

from statistics import mean
from typing import Any

from src.config import scoring_constants as scoring
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.event.event_factor_service import event_factor_stats
from src.services.factor.factor_parts.primitives import _round
from src.services.factor.factor_validation_identity import (
    CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    canonical_factor_validation_cache_key,
)
from src.utils.coercion import to_float as _to_float


DEFAULT_FACTORS = ("pe_ttm", "pb", "momentum_20d", "momentum_60d", "turnover_rate")

_STORE = TimescaleHistoricalStore()
# Cache discriminators for the research read. validate_factor (which fills the cache off-peak via
# factor.validation_refresh) defaults quantiles=5 and the endpoint historically passed
# min_samples_per_date=20 — these MUST match the refresh's validate_factor call to hit the cache.
_CACHE_QUANTILES = 5
_CACHE_MIN_SAMPLES = 20


def factor_research_conclusions(
    *,
    factors: list[str] | None = None,
    horizon_days: int = 20,
    window_days: int = 365,
    sample_limit: int = 80000,  # retained for caller compat; read path uses the warm cache, not detail
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for factor in factors or list(DEFAULT_FACTORS):
        try:
            # Read only the off-peak-warmed canonical neutralized namespace instead of the
            # ~102s detail recompute. compute_on_miss=False: a cold cache degrades here, never recomputes.
            cache_rows = _STORE.list_factor_validation_daily_stats(
                factor=canonical_factor_validation_cache_key(factor),
                horizon_days=horizon_days,
                window_days=window_days,
                quantiles=_CACHE_QUANTILES,
                min_samples_per_date=_CACHE_MIN_SAMPLES,
            )
            if not cache_rows or any(
                str(row.get("query_version") or "") != CANONICAL_FACTOR_VALIDATION_QUERY_VERSION
                for row in cache_rows
            ):
                rows.append(_missing_factor_row(factor, horizon_days, window_days))
                continue
            summary, sample_total = _summary_from_cached_daily(cache_rows)
            dates = len(cache_rows)
            rows.append({
                "factor": factor,
                "horizon_days": horizon_days,
                "window_days": window_days,
                "samples": sample_total,
                "dates": dates,
                "query_mode": "cached_daily_stats",
                "coverage": {"source": "factor_validation_daily_stats", "samples_basis": "sum_of_daily_samples"},
                "data_status": "ok",
                "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
                "mean_rank_ic": summary.get("mean_rank_ic"),
                "positive_rank_ic_ratio": summary.get("positive_rank_ic_ratio"),
                "mean_spread": summary.get("mean_spread"),
                "top_beats_bottom_ratio": summary.get("top_beats_bottom_ratio"),
                "effectiveness": _factor_effectiveness(summary, dates),
                "warning": _dates_warning(dates),
            })
        except Exception as exc:  # noqa: BLE001
            errors.append({"factor": factor, "error": str(exc)[:200]})
    return {
        "horizon_days": horizon_days,
        "window_days": window_days,
        "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
        "items": rows,
        "strong_factors": [row for row in rows if row.get("effectiveness") == "近期有效"],
        "weak_factors": [row for row in rows if row.get("effectiveness") in {"近期偏弱", "反向/失效"}],
        "missing_factors": [row["factor"] for row in rows if row.get("data_status") == "missing_cache"],
        "errors": errors,
    }


def _summary_from_cached_daily(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], int]:
    """Aggregate cached per-date stats into the endpoint's 4 effectiveness fields — identical to
    validate_factor's ``summary`` aggregation, except the cache stores ``_round(_, 6)`` daily values
    (so each field is ≤1e-6 from the full-precision original; architect-blessed口径, same cache口径
    the report path's ``_summarize_effectiveness`` already uses). Returns (summary, sum_daily_samples)."""
    rank_ics = [value for value in (_to_float(row.get("rank_ic")) for row in rows) if value is not None]
    spreads: list[float] = []
    tops: list[float] = []
    bottoms: list[float] = []
    sample_total = 0
    for row in rows:
        top = _to_float(row.get("top_return"))
        bottom = _to_float(row.get("bottom_return"))
        spread = _to_float(row.get("spread"))
        if spread is not None:
            spreads.append(spread)
        if top is not None:
            tops.append(top)
        if bottom is not None:
            bottoms.append(bottom)
        sample_total += int(row.get("samples") or 0)
    summary = {
        "mean_rank_ic": _round(mean(rank_ics), 6) if rank_ics else None,
        "positive_rank_ic_ratio": _round(sum(1 for value in rank_ics if value > 0) / len(rank_ics), 4) if rank_ics else None,
        "mean_spread": _round(mean(spreads), 6) if spreads else None,
        "top_beats_bottom_ratio": (
            _round(sum(1 for top, bottom in zip(tops, bottoms) if top > bottom) / len(tops), 4) if tops else None
        ),
    }
    return summary, sample_total


def _dates_warning(dates: int) -> str | None:
    """Mirror validate_factor's <20-effective-days smoke-test warning."""
    if dates < 20:
        return "有效交易日少于 20 天，结论只适合作快速烟测；请增大 sample_limit 或 window_days 后再做因子取舍。"
    return None


def _missing_factor_row(factor: str, horizon_days: int, window_days: int) -> dict[str, Any]:
    """Cold-cache degrade: honest missing marker, null metrics, no heavy recompute, no fabrication."""
    return {
        "factor": factor,
        "horizon_days": horizon_days,
        "window_days": window_days,
        "samples": None,
        "dates": 0,
        "query_mode": "cached_daily_stats",
        "coverage": {"source": "factor_validation_daily_stats", "samples_basis": "sum_of_daily_samples"},
        "data_status": "missing_cache",
        "query_version": None,
        "mean_rank_ic": None,
        "positive_rank_ic_ratio": None,
        "mean_spread": None,
        "top_beats_bottom_ratio": None,
        "effectiveness": "数据缺失",
        "warning": "验证缓存未就绪，待 off-peak 刷新（factor.validation_refresh）",
    }


def event_research_conclusions(*, ts_code: str | None = None, days: int = 365, limit: int = 5000) -> dict[str, Any]:
    stats = event_factor_stats(ts_code=ts_code, days=days, limit=limit)
    source_rows = list((stats.get("source_stats") or {}).values())
    type_rows = list(stats.get("event_type_stats") or [])
    return {
        "ts_code": ts_code,
        "days": days,
        "samples": stats.get("samples"),
        "source_conclusions": _rank_event_rows(source_rows),
        "event_type_conclusions": _rank_event_rows(type_rows)[:15],
        "highlights": stats.get("highlights") or {},
        "raw": stats,
    }


def stock_research_conclusions(ts_code: str, *, days: int = 365) -> dict[str, Any]:
    return {
        "ts_code": ts_code.upper(),
        "factor_research": factor_research_conclusions(window_days=days),
        "event_research": event_research_conclusions(ts_code=ts_code.upper(), days=days, limit=3000),
        "global_event_research": event_research_conclusions(ts_code=None, days=days, limit=5000),
    }


def _factor_effectiveness(summary: dict[str, Any], dates: Any) -> str:
    if int(dates or 0) < scoring.RESEARCH_CONCLUSION_MIN_DATES:
        return "样本不足"
    rank_ic = _to_float(summary.get("mean_rank_ic"))
    spread = _to_float(summary.get("mean_spread"))
    hit = _to_float(summary.get("top_beats_bottom_ratio"))
    pos_ratio = _to_float(summary.get("positive_rank_ic_ratio"))
    if (
        rank_ic is not None
        and rank_ic >= scoring.RESEARCH_CONCLUSION_RANK_IC_EFFECTIVE_MIN
        and (spread or 0) > scoring.RESEARCH_CONCLUSION_SPREAD_EFFECTIVE_MIN
        and (hit or 0) >= scoring.RESEARCH_CONCLUSION_HIT_EFFECTIVE_MIN
    ):
        return "近期有效"
    if (
        rank_ic is not None
        and rank_ic <= scoring.RESEARCH_CONCLUSION_RANK_IC_REVERSE_MAX
        and (spread or 0) < scoring.RESEARCH_CONCLUSION_SPREAD_REVERSE_MAX
    ):
        return "反向/失效"
    if pos_ratio is not None and pos_ratio < scoring.RESEARCH_CONCLUSION_POS_RATIO_WEAK_MAX:
        return "近期偏弱"
    return "中性"


def _rank_event_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        validated = int(row.get("validated") or 0)
        avg_score = _to_float(row.get("avg_score")) or 0.0
        win_rate = _to_float(row.get("win_rate"))
        t5 = _to_float(row.get("avg_t5_return_pct"))
        out.append({
            **row,
            "research_weight": _event_weight(validated=validated, avg_score=avg_score, win_rate=win_rate, t5=t5),
        })
    return sorted(out, key=lambda r: (r.get("effectiveness") == "历史有效", r.get("validated") or 0, r.get("research_weight") or 0), reverse=True)


def _event_weight(*, validated: int, avg_score: float, win_rate: float | None, t5: float | None) -> float:
    if validated <= 0:
        return 0.0
    score = avg_score
    if win_rate is not None:
        score += (win_rate - scoring.RESEARCH_EVENT_WEIGHT_WIN_RATE_BASELINE) * scoring.RESEARCH_EVENT_WEIGHT_WIN_RATE_MULTIPLIER
    if t5 is not None:
        clamp_value = scoring.RESEARCH_EVENT_WEIGHT_T5_CLAMP
        score += max(-clamp_value, min(clamp_value, t5 / scoring.RESEARCH_EVENT_WEIGHT_T5_DIVISOR))
    return round(score, 4)
