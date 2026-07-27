from __future__ import annotations

import json
from copy import deepcopy
from datetime import date, datetime
from statistics import mean
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from src.config import scoring_constants as scoring
from src.infrastructure.cache import cache_key, get_json, set_json
from src.infrastructure.postgres import session_scope
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.utils.coercion import to_float as _to_float


BASE_FACTOR_WEIGHTS: dict[str, float] = scoring.MARKET_REGIME_BASE_FACTOR_WEIGHTS

RESOURCE_KEYWORDS = ("铜", "铝", "钢", "煤", "石油", "黄金", "稀土", "有色", "矿", "化工")
GROWTH_KEYWORDS = ("软件", "半导体", "通信", "电子", "AI", "人工智能", "新能源", "机器人", "计算机")
DEFENSIVE_KEYWORDS = ("银行", "保险", "医药", "公用", "电力", "食品", "饮料")
_TIMESCALE_STORE = TimescaleHistoricalStore()
ONLINE_REGIME_SAMPLE_LIMIT = 1200
FULL_MARKET_REGIME_SAMPLE_LIMIT = 10_000
MARKET_REGIME_CACHE_TTL_SECONDS = 300
MARKET_REGIME_SNAPSHOT_SCOPE = "all_market"
MARKET_REGIME_QUERY_VERSION = "v1"


def _round(value: Any, digits: int = 4) -> float | None:
    numeric = _to_float(value)
    return round(numeric, digits) if numeric is not None else None


def _pct(current: Any, previous: Any) -> float | None:
    cur = _to_float(current)
    prev = _to_float(previous)
    if cur is None or prev in (None, 0):
        return None
    return (cur / prev - 1.0) * 100


def _normalize(weights: dict[str, float]) -> dict[str, float]:
    cleaned = {k: max(scoring.MARKET_REGIME_MIN_WEIGHT, float(v)) for k, v in weights.items()}
    total = sum(cleaned.values())
    return {k: round(v / total, 4) for k, v in cleaned.items()}


def _tilt(weights: dict[str, float], keys: list[str], delta: float) -> None:
    for key in keys:
        if key in weights:
            weights[key] += delta


def _classify_industry_style(industry: str | None) -> str:
    text = str(industry or "")
    if any(k in text for k in RESOURCE_KEYWORDS):
        return "resource_cycle"
    if any(k in text for k in GROWTH_KEYWORDS):
        return "growth_theme"
    if any(k in text for k in DEFENSIVE_KEYWORDS):
        return "defensive_yield"
    return "broad_market"


def _latest_trade_date() -> str | None:
    latest = _latest_trade_date_value()
    return latest.isoformat() if latest else None


def _latest_trade_date_value() -> date | None:
    try:
        latest = _TIMESCALE_STORE.latest_synced_market_date()
        if latest:
            return latest
    except (RuntimeError, SQLAlchemyError):
        pass
    return None


def _market_returns(window: int, sample_limit: int = ONLINE_REGIME_SAMPLE_LIMIT) -> dict[str, Any]:
    try:
        rows = _TIMESCALE_STORE.market_return_rows(window=window, sample_limit=sample_limit)
    except (RuntimeError, SQLAlchemyError, ValueError):
        rows = []
    returns = [_pct(row.get("latest_close"), row.get("prev_close")) for row in rows]
    returns = [v for v in returns if v is not None]
    latest_pcts = [_to_float(row.get("pct_chg")) for row in rows]
    latest_pcts = [v for v in latest_pcts if v is not None]
    up_ratio = sum(1 for v in latest_pcts if v > 0) / len(latest_pcts) if latest_pcts else None
    return {
        "window": window,
        "samples": len(returns),
        "mean_return_pct": _round(mean(returns), 4) if returns else None,
        "median_like_return_pct": _round(sorted(returns)[len(returns) // 2], 4) if returns else None,
        "latest_up_ratio": _round(up_ratio, 4),
    }


def _style_spreads(window: int = 20, sample_limit: int = ONLINE_REGIME_SAMPLE_LIMIT) -> dict[str, Any]:
    try:
        rows = _TIMESCALE_STORE.style_spread_rows(window=window, sample_limit=sample_limit)
    except (RuntimeError, SQLAlchemyError, ValueError):
        rows = []

    enriched = []
    for row in rows:
        ret = _pct(row.get("latest_close"), row.get("prev_close"))
        if ret is None:
            continue
        enriched.append({**row, "ret": ret})
    if not enriched:
        return {"window": window, "samples": 0}

    mv_rows = [r for r in enriched if _to_float(r.get("total_mv")) is not None]
    mv_sorted = sorted(mv_rows, key=lambda r: _to_float(r.get("total_mv")) or 0)
    mv_bucket = max(1, len(mv_sorted) // 5)
    small_ret = mean([r["ret"] for r in mv_sorted[:mv_bucket]]) if mv_sorted else None
    large_ret = mean([r["ret"] for r in mv_sorted[-mv_bucket:]]) if mv_sorted else None

    value_rows = [r for r in enriched if _to_float(r.get("pe_ttm")) is not None and _to_float(r.get("pb")) is not None]
    value_sorted = sorted(value_rows, key=lambda r: (_to_float(r.get("pe_ttm")) or 9999) + (_to_float(r.get("pb")) or 9999) * 8)
    value_bucket = max(1, len(value_sorted) // 5)
    value_ret = mean([r["ret"] for r in value_sorted[:value_bucket]]) if value_sorted else None
    growth_ret = mean([r["ret"] for r in value_sorted[-value_bucket:]]) if value_sorted else None

    industry_returns: dict[str, list[float]] = {}
    for row in enriched:
        industry = str(row.get("industry") or "未知")
        industry_returns.setdefault(industry, []).append(float(row["ret"]))
    leaders = sorted(
        [
            {"industry": k, "return_pct": _round(mean(v), 4), "samples": len(v), "style": _classify_industry_style(k)}
            for k, v in industry_returns.items()
            if len(v) >= 3
        ],
        key=lambda item: item["return_pct"] if item["return_pct"] is not None else -999,
        reverse=True,
    )[:8]

    return {
        "window": window,
        "samples": len(enriched),
        "small_cap_return_pct": _round(small_ret, 4),
        "large_cap_return_pct": _round(large_ret, 4),
        "small_vs_large_spread_pct": _round((small_ret - large_ret) if small_ret is not None and large_ret is not None else None, 4),
        "value_return_pct": _round(value_ret, 4),
        "growth_proxy_return_pct": _round(growth_ret, 4),
        "value_vs_growth_spread_pct": _round((value_ret - growth_ret) if value_ret is not None and growth_ret is not None else None, 4),
        "industry_leaders": leaders,
    }


def _style_tilts_detail(
    style_tilts: list[str],
    *,
    small_spread: float | None,
    value_spread: float | None,
) -> list[dict[str, Any]]:
    """⑯ 把已算 spread 重组到每个 tilt(不改算法):size 系→small_vs_large、value/growth→value_vs_growth;
    leader 派生的 tilt(如 resource_cycle)/balanced 无对应 spread → value=None(诚实,不臆造数值)。"""
    tilt_values = {"small_cap": small_spread, "large_cap": small_spread, "value": value_spread, "growth": value_spread}
    return [{"label": t, "value": tilt_values.get(t)} for t in style_tilts]


def _load_regime_snapshot(data_latest_date: date | None) -> dict[str, Any] | None:
    if data_latest_date is None:
        return None
    try:
        with session_scope() as session:
            exists = session.execute(text("SELECT to_regclass('public.market_regime_snapshots')")).scalar_one_or_none()
            if not exists:
                return None
            row = session.execute(
                text(
                    """
                    SELECT result, generated_at, sample_policy, sample_count
                    FROM market_regime_snapshots
                    WHERE data_latest_date = :data_latest_date
                      AND scope = :scope
                      AND query_version = :query_version
                    """
                ),
                {
                    "data_latest_date": data_latest_date,
                    "scope": MARKET_REGIME_SNAPSHOT_SCOPE,
                    "query_version": MARKET_REGIME_QUERY_VERSION,
                },
            ).mappings().one_or_none()
    except (RuntimeError, SQLAlchemyError, ValueError, TypeError):
        return None
    if not row or not isinstance(row.get("result"), dict):
        return None
    result = deepcopy(row["result"])
    result["query_mode"] = "market_regime_snapshot_cache"
    result["snapshot"] = {
        "cache_hit": True,
        "generated_at": str(row.get("generated_at")) if row.get("generated_at") is not None else None,
        "sample_policy": row.get("sample_policy"),
        "sample_count": int(row.get("sample_count") or 0),
    }
    return result


def _save_regime_snapshot(result: dict[str, Any], *, data_latest_date: date, sample_count: int) -> None:
    try:
        with session_scope() as session:
            exists = session.execute(text("SELECT to_regclass('public.market_regime_snapshots')")).scalar_one_or_none()
            if not exists:
                return
            session.execute(
                text(
                    """
                    INSERT INTO market_regime_snapshots (
                        data_latest_date, scope, query_version, sample_policy,
                        sample_count, result, generated_at
                    )
                    VALUES (
                        :data_latest_date, :scope, :query_version, :sample_policy,
                        :sample_count, CAST(:result AS jsonb), now()
                    )
                    ON CONFLICT (data_latest_date, scope, query_version)
                    DO UPDATE SET
                        sample_policy = EXCLUDED.sample_policy,
                        sample_count = EXCLUDED.sample_count,
                        result = EXCLUDED.result,
                        generated_at = now()
                    """
                ),
                {
                    "data_latest_date": data_latest_date,
                    "scope": MARKET_REGIME_SNAPSHOT_SCOPE,
                    "query_version": MARKET_REGIME_QUERY_VERSION,
                    "sample_policy": "all_market_latest_quote_date",
                    "sample_count": int(sample_count),
                    "result": json.dumps(result, ensure_ascii=False, default=str),
                },
            )
    except (RuntimeError, SQLAlchemyError, ValueError, TypeError):
        return


def compute_market_regime(
    *,
    force_refresh: bool = False,
    cache_ttl_seconds: int = MARKET_REGIME_CACHE_TTL_SECONDS,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    latest_date_value = _latest_trade_date_value()
    latest_trade_date = latest_date_value.isoformat() if latest_date_value else None
    # PM-3b 子项3：Redis 共享缓存替原进程内 dict——DRAMATIQ_PROCESSES>1 各 worker 共享同一 key、
    # 不再各自重算。key 按 latest_trade_date 单值（新交易日自动换 key、旧 key 随 TTL 过期）。
    # 用低层 get_json/set_json（非 get_or_set_json，后者会包 redis_cache 元字段改输出形）。
    cache_redis_key = cache_key("market_regime", MARKET_REGIME_QUERY_VERSION, latest_trade_date or "none")
    read_ttl = max(0, int(cache_ttl_seconds))
    # 写 TTL：普通调用用 read_ttl;force_refresh（refresh 传 ttl=0）用默认窗口，覆盖同 key 陈旧值。
    write_ttl = read_ttl if read_ttl > 0 else (MARKET_REGIME_CACHE_TTL_SECONDS if force_refresh else 0)

    if not force_refresh and read_ttl > 0:
        cached = get_json(cache_redis_key)
        if cached.hit and isinstance(cached.value, dict):
            return cached.value
        # cached.hit=False（miss 或 Redis 不可用/断路）→ 继续实时算（honest 降级，不报错/不造假）

    if not force_refresh:
        snapshot = _load_regime_snapshot(latest_date_value)
        if snapshot is not None:
            if write_ttl > 0:
                set_json(cache_redis_key, snapshot, ttl_seconds=write_ttl)
            return snapshot

    ret20 = _market_returns(20, sample_limit=FULL_MARKET_REGIME_SAMPLE_LIMIT)
    ret60 = _market_returns(60, sample_limit=FULL_MARKET_REGIME_SAMPLE_LIMIT)
    style = _style_spreads(20, sample_limit=FULL_MARKET_REGIME_SAMPLE_LIMIT)
    mean20 = _to_float(ret20.get("mean_return_pct"))
    mean60 = _to_float(ret60.get("mean_return_pct"))
    up_ratio = _to_float(ret20.get("latest_up_ratio"))

    if (
        mean20 is not None
        and mean60 is not None
        and up_ratio is not None
        and mean20 > scoring.MARKET_REGIME_RISK_ON_MEAN20
        and mean60 > scoring.MARKET_REGIME_RISK_ON_MEAN60
        and up_ratio >= scoring.MARKET_REGIME_RISK_ON_UP_RATIO
    ):
        market_phase = "risk_on"
        market_label = "风险偏好回升"
    elif (
        mean20 is not None
        and mean60 is not None
        and up_ratio is not None
        and mean20 < scoring.MARKET_REGIME_RISK_OFF_MEAN20
        and mean60 < scoring.MARKET_REGIME_RISK_OFF_MEAN60
        and up_ratio <= scoring.MARKET_REGIME_RISK_OFF_UP_RATIO
    ):
        market_phase = "risk_off"
        market_label = "风险偏好收缩"
    elif mean20 is not None and mean20 > scoring.MARKET_REGIME_REBOUND_MEAN20:
        market_phase = "rebound"
        market_label = "反弹/修复"
    elif mean20 is not None and mean20 < scoring.MARKET_REGIME_PULLBACK_MEAN20:
        market_phase = "pullback"
        market_label = "回撤/震荡偏弱"
    else:
        market_phase = "neutral"
        market_label = "震荡均衡"

    small_spread = _to_float(style.get("small_vs_large_spread_pct"))
    value_spread = _to_float(style.get("value_vs_growth_spread_pct"))
    leaders = style.get("industry_leaders") or []
    leader_styles = [item.get("style") for item in leaders[:3]]

    tilts: list[str] = []
    if small_spread is not None and small_spread > scoring.MARKET_REGIME_STYLE_SPREAD_CUTOFF:
        tilts.append("small_cap")
    elif small_spread is not None and small_spread < -scoring.MARKET_REGIME_STYLE_SPREAD_CUTOFF:
        tilts.append("large_cap")
    if value_spread is not None and value_spread > scoring.MARKET_REGIME_STYLE_SPREAD_CUTOFF:
        tilts.append("value")
    elif value_spread is not None and value_spread < -scoring.MARKET_REGIME_STYLE_SPREAD_CUTOFF:
        tilts.append("growth")
    if leader_styles:
        dominant = max(set(leader_styles), key=leader_styles.count)
        if dominant != "broad_market":
            tilts.append(str(dominant))

    weights = dict(BASE_FACTOR_WEIGHTS)
    reasons: list[str] = []
    if market_phase in {"risk_on", "rebound"}:
        _tilt(weights, ["momentum", "growth", "event", "liquidity"], scoring.MARKET_REGIME_RISK_PHASE_POSITIVE_TILT)
        _tilt(weights, ["valuation", "leverage"], scoring.MARKET_REGIME_RISK_PHASE_NEGATIVE_TILT)
        reasons.append("风险偏好改善时提高动量、成长、事件和流动性权重。")
    elif market_phase in {"risk_off", "pullback"}:
        _tilt(weights, ["quality", "leverage", "valuation", "data_quality"], scoring.MARKET_REGIME_RISK_PHASE_POSITIVE_TILT)
        _tilt(weights, ["momentum", "event", "liquidity"], scoring.MARKET_REGIME_RISK_PHASE_NEGATIVE_TILT)
        reasons.append("风险偏好收缩时提高质量、杠杆风险和估值纪律权重。")

    if "small_cap" in tilts:
        _tilt(weights, ["liquidity", "event", "momentum"], scoring.MARKET_REGIME_SIZE_STYLE_TILT)
        reasons.append("小盘占优时提高流动性、事件和动量敏感度。")
    if "large_cap" in tilts:
        _tilt(weights, ["quality", "valuation"], scoring.MARKET_REGIME_SIZE_STYLE_TILT)
        reasons.append("大盘占优时提高质量和估值稳定性权重。")
    if "value" in tilts:
        _tilt(weights, ["valuation", "dividend_adjustment"], scoring.MARKET_REGIME_VALUE_STYLE_TILT)
        reasons.append("价值风格占优时提高估值和分红除权权重。")
    if "growth" in tilts or "growth_theme" in tilts:
        _tilt(weights, ["growth", "momentum"], scoring.MARKET_REGIME_GROWTH_STYLE_TILT)
        reasons.append("成长主题占优时提高成长和趋势动量权重。")
    if "resource_cycle" in tilts:
        _tilt(weights, ["momentum", "event", "valuation"], scoring.MARKET_REGIME_RESOURCE_STYLE_TILT)
        reasons.append("资源/周期行业领涨时提高事件催化、动量和估值锚权重。")
    if "defensive_yield" in tilts:
        _tilt(weights, ["quality", "leverage", "dividend_adjustment"], scoring.MARKET_REGIME_DEFENSIVE_STYLE_TILT)
        reasons.append("防御/红利风格占优时提高质量、杠杆和分红权重。")

    dynamic_weights = _normalize(weights)
    _style_tilts = tilts or ["balanced"]
    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "latest_trade_date": latest_trade_date,
        "query_mode": "timescale_full_market_regime",
        "market_phase": market_phase,
        "market_label": market_label,
        "style_tilts": _style_tilts,
        "style_tilts_detail": _style_tilts_detail(_style_tilts, small_spread=small_spread, value_spread=value_spread),
        "base_weights": BASE_FACTOR_WEIGHTS,
        "dynamic_weights": dynamic_weights,
        "adjustment_reasons": reasons or ["市场风格信号不强，保持基础权重。"],
        "signals": {
            "market_return_20d": ret20,
            "market_return_60d": ret60,
            "style_spreads": style,
        },
        "snapshot": {
            "cache_hit": False,
            "sample_policy": "all_market_latest_quote_date",
            "sample_count": int(max(ret20.get("samples") or 0, ret60.get("samples") or 0, style.get("samples") or 0)),
        },
    }
    if latest_date_value is not None:
        if checkpoint is not None:
            checkpoint("research_snapshot.market_regime.before_persist")
        _save_regime_snapshot(
            result,
            data_latest_date=latest_date_value,
            sample_count=int(result["snapshot"]["sample_count"] or 0),
        )
    if latest_trade_date and write_ttl > 0:
        if checkpoint is not None:
            checkpoint("research_snapshot.market_regime.before_cache_write")
        set_json(cache_redis_key, result, ttl_seconds=write_ttl)
    return result


def refresh_market_regime_snapshot(
    *,
    force_refresh: bool = True,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    return compute_market_regime(
        force_refresh=force_refresh,
        cache_ttl_seconds=0,
        checkpoint=checkpoint,
    )
