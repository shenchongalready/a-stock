from __future__ import annotations

import json
from datetime import datetime
from math import isfinite
from statistics import mean
from typing import Any

from src.config import scoring_constants as scoring
from src.services.event_query_service import list_event_impacts_for_factor_stats
from src.utils.coercion import to_float as _to_float


def _round(value: Any, digits: int = 4) -> float | None:
    numeric = _finite_float(value)
    return round(numeric, digits) if numeric is not None else None


def _finite_float(value: Any) -> float | None:
    numeric = _to_float(value)
    return numeric if numeric is not None and isfinite(numeric) else None


def _parse_json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def _horizon_return(validation: dict[str, Any], horizon: str) -> float | None:
    horizons = validation.get("horizons")
    if not isinstance(horizons, dict):
        return None
    item = horizons.get(horizon)
    if not isinstance(item, dict):
        return None
    if not item.get("available"):
        return None
    return _finite_float(item.get("return_pct"))


def _validation_score(validation: dict[str, Any]) -> float | None:
    score = _finite_float(validation.get("score"))
    if score is not None:
        return score
    verdict = str(validation.get("verdict") or "").lower()
    return scoring.EVENT_FACTOR_VERDICT_SCORES.get(verdict)


def _direction_adjusted_return(value: float | None, direction: Any) -> float | None:
    if value is None:
        return None
    normalized = str(direction or "").strip().lower()
    if normalized == "positive":
        return value
    if normalized == "negative":
        return -value
    return None


def _empty_bucket(key: str, label: str | None = None) -> dict[str, Any]:
    return {
        "key": key,
        "label": label or key,
        "samples": 0,
        "validated": 0,
        "pending": 0,
        "insufficient_data": 0,
        "confirmed": 0,
        "contradicted": 0,
        "win_rate": None,
        "avg_score": None,
        "avg_t1_return_pct": None,
        "avg_t3_return_pct": None,
        "avg_t5_return_pct": None,
        "decay_t5_minus_t1_pct": None,
        "t1_positive_rate": None,
        "t3_positive_rate": None,
        "t5_positive_rate": None,
        "decay_direction": None,
        "conclusion": None,
    }


def _summarize_bucket(key: str, rows: list[dict[str, Any]], label: str | None = None) -> dict[str, Any]:
    bucket = _empty_bucket(key, label)
    scores: list[float] = []
    returns: dict[str, list[float]] = {"T+1": [], "T+3": [], "T+5": []}
    for row in rows:
        validation = _parse_json(row.get("market_validation"))
        status = str(validation.get("status") or "").lower()
        verdict = str(validation.get("verdict") or "").lower()
        bucket["samples"] += 1
        if status in {"validated", "partial"}:
            bucket["validated"] += 1
        elif status == "pending":
            bucket["pending"] += 1
        elif status == "insufficient_data":
            bucket["insufficient_data"] += 1
        if verdict == "confirmed":
            bucket["confirmed"] += 1
        if verdict == "contradicted":
            bucket["contradicted"] += 1
        score = _validation_score(validation)
        if score is not None:
            scores.append(score)
        for horizon in returns:
            value = _direction_adjusted_return(
                _horizon_return(validation, horizon),
                row.get("impact_direction") or row.get("polarity"),
            )
            if value is not None:
                returns[horizon].append(value)

    return _finalize_bucket(
        bucket,
        score_mean=mean(scores) if scores else None,
        return_means={key: mean(values) if values else None for key, values in returns.items()},
        positive_rates={
            key: (sum(1 for value in values if value > 0) / len(values)) if values else None
            for key, values in returns.items()
        },
    )


def _finalize_bucket(
    bucket: dict[str, Any],
    *,
    score_mean: float | None,
    return_means: dict[str, float | None],
    positive_rates: dict[str, float | None],
) -> dict[str, Any]:
    """Apply the one public rounding/conclusion policy to raw and aggregate primitives."""
    if bucket["validated"]:
        bucket["win_rate"] = round(bucket["confirmed"] / bucket["validated"], 4)
    bucket["avg_score"] = _round(score_mean, 4)
    for horizon, suffix in (("T+1", "t1"), ("T+3", "t3"), ("T+5", "t5")):
        bucket[f"avg_{suffix}_return_pct"] = _round(return_means.get(horizon), 4)
        bucket[f"{suffix}_positive_rate"] = _round(positive_rates.get(horizon), 4)
    if bucket["avg_t1_return_pct"] is not None and bucket["avg_t5_return_pct"] is not None:
        bucket["decay_t5_minus_t1_pct"] = _round(
            bucket["avg_t5_return_pct"] - bucket["avg_t1_return_pct"], 4
        )
    bucket["effectiveness"] = _bucket_effectiveness(bucket)
    bucket["decay_direction"] = _decay_direction(bucket)
    bucket["conclusion"] = _bucket_conclusion(bucket)
    return bucket


def _bucket_effectiveness(bucket: dict[str, Any]) -> str:
    validated = int(bucket.get("validated") or 0)
    win_rate = _to_float(bucket.get("win_rate"))
    avg_score = _to_float(bucket.get("avg_score"))
    t5 = _to_float(bucket.get("avg_t5_return_pct"))
    if validated < scoring.EVENT_FACTOR_MIN_VALIDATED_SAMPLES:
        return "样本不足"
    if (win_rate is not None and win_rate >= scoring.EVENT_FACTOR_EFFECTIVE_WIN_RATE) or (
        avg_score is not None
        and avg_score >= scoring.EVENT_FACTOR_EFFECTIVE_AVG_SCORE
        and (t5 or 0) >= scoring.EVENT_FACTOR_EFFECTIVE_MIN_T5_RETURN
    ):
        return "历史有效"
    # GROUNDED: EVENT-SEVERITY-001 anchors the strong-negative line to
    # win_rate<=0.2 or T+5<-1%; keep this event-study口径 here, not a config knob.
    if (win_rate is not None and win_rate <= 0.2) or (t5 is not None and t5 < -1.0):
        return "历史偏弱"
    return "中性"


def _decay_direction(bucket: dict[str, Any]) -> str | None:
    decay = _to_float(bucket.get("decay_t5_minus_t1_pct"))
    if decay is None:
        return None
    if decay >= scoring.EVENT_FACTOR_DECAY_CONTINUATION_CUTOFF:
        return "延续"
    if decay <= scoring.EVENT_FACTOR_DECAY_WEAKENING_CUTOFF:
        return "衰减"
    return "平稳"


def _bucket_conclusion(bucket: dict[str, Any]) -> str:
    label = str(bucket.get("label") or bucket.get("key") or "事件")
    validated = int(bucket.get("validated") or 0)
    if validated < scoring.EVENT_FACTOR_MIN_VALIDATED_SAMPLES:
        pending = int(bucket.get("pending") or 0)
        if pending:
            return f"{label}已有 {pending} 条样本等待后续交易日价格，暂不作为强结论。"
        return f"{label}验证样本不足，暂不作为强结论。"
    win_rate = _to_float(bucket.get("win_rate"))
    t1 = _to_float(bucket.get("avg_t1_return_pct"))
    t5 = _to_float(bucket.get("avg_t5_return_pct"))
    decay = bucket.get("decay_direction") or _decay_direction(bucket) or "未知"
    return (
        f"{label}近样本胜率 {round((win_rate or 0) * 100, 1)}%，"
        f"T+1均值 {_fmt_pct(t1)}，T+5均值 {_fmt_pct(t5)}，短线表现{decay}。"
    )


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:+.2f}%"


def _impact_rows(*, ts_code: str | None = None, days: int = 365, limit: int = 5000) -> list[dict[str, Any]]:
    return list_event_impacts_for_factor_stats(ts_code=ts_code, days=days, limit=limit)


def _contains_source(row: dict[str, Any], source: str) -> bool:
    return source in str(row.get("sources") or "")


def event_factor_stats(*, ts_code: str | None = None, days: int = 365, limit: int = 5000) -> dict[str, Any]:
    rows = _impact_rows(ts_code=ts_code, days=days, limit=limit)
    return _event_factor_stats_from_rows(rows, ts_code=ts_code, days=days)


_SOURCE_LABELS = {
    "cninfo": "公告事件",
    "ths_hot": "热榜事件",
    "eastmoney_fund_flow": "资金流事件",
    "dragon_tiger": "龙虎榜事件",
    "industry_fund_flow": "行业资金流事件",
    "eastmoney_stock": "个股新闻事件",
}


def _event_factor_stats_from_rows(
    rows: list[dict[str, Any]], *, ts_code: str | None, days: int
) -> dict[str, Any]:
    by_type: dict[str, list[dict[str, Any]]] = {}
    by_source: dict[str, list[dict[str, Any]]] = {
        "cninfo": [],
        "ths_hot": [],
        "eastmoney_fund_flow": [],
        "dragon_tiger": [],
        "industry_fund_flow": [],
        "eastmoney_stock": [],
    }
    for row in rows:
        by_type.setdefault(str(row.get("event_type") or "unknown"), []).append(row)
        for source in by_source:
            if _contains_source(row, source):
                by_source[source].append(row)

    event_types = sorted(
        [_summarize_bucket(key, items) for key, items in by_type.items()],
        key=lambda item: (item["validated"], item["avg_score"] or 0),
        reverse=True,
    )
    source_stats = {
        source: _summarize_bucket(source, items, _SOURCE_LABELS[source])
        for source, items in by_source.items()
    }

    return _build_event_factor_stats(
        ts_code=ts_code,
        days=days,
        samples=len(rows),
        event_types=event_types,
        source_stats=source_stats,
    )


def _build_event_factor_stats(
    *,
    ts_code: str | None,
    days: int,
    samples: int,
    event_types: list[dict[str, Any]],
    source_stats: dict[str, dict[str, Any]],
) -> dict[str, Any]:

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "ts_code": ts_code,
        "days": days,
        "samples": samples,
        "event_type_stats": event_types[:30],
        "source_stats": source_stats,
        "highlights": {
            "announcement_win_rate": source_stats["cninfo"]["win_rate"],
            "hot_decay_t5_minus_t1_pct": source_stats["ths_hot"]["decay_t5_minus_t1_pct"],
            "fund_flow_avg_score": source_stats["eastmoney_fund_flow"]["avg_score"],
            "dragon_tiger_avg_t5_return_pct": source_stats["dragon_tiger"]["avg_t5_return_pct"],
            "hot_validated": source_stats["ths_hot"]["validated"],
            "fund_flow_validated": source_stats["eastmoney_fund_flow"]["validated"],
            "dragon_tiger_validated": source_stats["dragon_tiger"]["validated"],
        },
    }


def event_factor_global_context(*, days: int = 365) -> dict[str, Any]:
    global_stats = event_factor_stats(ts_code=None, days=days, limit=5000)
    return {
        "samples": global_stats.get("samples"),
        "top_event_types": (global_stats.get("event_type_stats") or [])[:8],
        "source_stats": global_stats.get("source_stats"),
        "highlights": global_stats.get("highlights"),
    }


def event_factor_context_for_stock(
    ts_code: str,
    *,
    days: int = 365,
    global_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stats = event_factor_stats(ts_code=ts_code, days=days, limit=2000)
    return {
        "stock": stats,
        "global": global_context or event_factor_global_context(days=days),
    }
