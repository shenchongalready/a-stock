from __future__ import annotations

import logging
from datetime import date, datetime
from statistics import mean
from typing import Any, Literal

from src.infrastructure.postgres import fetch_all
from src.services.ops import config_service
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.public_error_service import (
    FUND_FLOW_COVERAGE,
    FUND_FLOW_SOURCE,
    capture_public_exception,
    project_fund_flow_errors,
    public_error_message,
)
from src.services.providers.eastmoney_fund_flow_service import fetch_fund_flow
from src.utils.coercion import to_float_loose_dash as _to_float
from src.utils.market_units import moneyflow_to_yuan

logger = logging.getLogger(__name__)

FundFlowProvider = Literal["eastmoney", "tushare"]
FundFlowFrequency = Literal["realtime_minute", "daily"]
_TIMESCALE_STORE = TimescaleHistoricalStore()
_DAILY_CACHE_PROVIDERS_PER_DATE = 2
_PUBLIC_POINT_FIELDS = (
    "ts_code",
    "time",
    "trade_time",
    "trade_date",
    "provider",
    "frequency",
    "main_net",
    "small_net",
    "medium_net",
    "big_net",
    "super_big_net",
    "buy_lg_amount",
    "sell_lg_amount",
    "buy_elg_amount",
    "sell_elg_amount",
    "net_mf_amount",
    "source_quality",
)
_PUBLIC_REALTIME_FIELDS = (
    "ts_code",
    "code",
    "name",
    "klt",
    "fetched_at",
)


def _base_source_quality(*, provider: FundFlowProvider, frequency: FundFlowFrequency) -> str:
    return "primary" if provider == "tushare" else "realtime" if frequency == "realtime_minute" else "fallback"


def _to_date_text(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        return text[:10]
    if len(text) >= 8 and text[:8].isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return text[:10]

def _point(
    *,
    ts_code: str,
    trade_time: str | None,
    trade_date: str | None,
    provider: FundFlowProvider,
    frequency: FundFlowFrequency,
    main_net: Any = None,
    small_net: Any = None,
    medium_net: Any = None,
    big_net: Any = None,
    super_big_net: Any = None,
    buy_lg_amount: Any = None,
    sell_lg_amount: Any = None,
    buy_elg_amount: Any = None,
    sell_elg_amount: Any = None,
    net_mf_amount: Any = None,
    raw: dict[str, Any] | None = None,
) -> dict[str, Any]:
    main = _to_float(main_net)
    net_mf = _to_float(net_mf_amount)
    resolved_main = main if main is not None else net_mf
    return {
        "ts_code": ts_code.upper(),
        "time": trade_time or trade_date,
        "trade_time": trade_time,
        "trade_date": trade_date,
        "provider": provider,
        "frequency": frequency,
        "main_net": resolved_main,
        "small_net": _to_float(small_net),
        "medium_net": _to_float(medium_net),
        "big_net": _to_float(big_net),
        "super_big_net": _to_float(super_big_net),
        "buy_lg_amount": _to_float(buy_lg_amount),
        "sell_lg_amount": _to_float(sell_lg_amount),
        "buy_elg_amount": _to_float(buy_elg_amount),
        "sell_elg_amount": _to_float(sell_elg_amount),
        "net_mf_amount": net_mf,
        "source_quality": "partial" if resolved_main is None else _base_source_quality(provider=provider, frequency=frequency),
        "raw": raw or {},
    }

def normalize_eastmoney_point(ts_code: str, row: dict[str, Any], *, frequency: FundFlowFrequency) -> dict[str, Any]:
    trade_time = str(row.get("time") or "") or None
    return _point(
        ts_code=ts_code,
        trade_time=trade_time,
        trade_date=_to_date_text(trade_time),
        provider="eastmoney",
        frequency=frequency,
        main_net=row.get("main_net"),
        small_net=row.get("small_net"),
        medium_net=row.get("medium_net"),
        big_net=row.get("big_net"),
        super_big_net=row.get("super_big_net"),
        raw=row,
    )

def normalize_tushare_moneyflow_row(ts_code: str, row: dict[str, Any]) -> dict[str, Any]:
    buy_sm = _tushare_money_yuan(row.get("buy_sm_amount"))
    sell_sm = _tushare_money_yuan(row.get("sell_sm_amount"))
    buy_md = _tushare_money_yuan(row.get("buy_md_amount"))
    sell_md = _tushare_money_yuan(row.get("sell_md_amount"))
    buy_lg = _tushare_money_yuan(row.get("buy_lg_amount"))
    buy_elg = _tushare_money_yuan(row.get("buy_elg_amount"))
    sell_lg = _tushare_money_yuan(row.get("sell_lg_amount"))
    sell_elg = _tushare_money_yuan(row.get("sell_elg_amount"))
    net = _tushare_money_yuan(row.get("net_mf_amount"))
    main_components = (buy_lg, sell_lg, buy_elg, sell_elg)
    if net is None and all(value is not None for value in main_components):
        net = float(buy_lg) + float(buy_elg) - float(sell_lg) - float(sell_elg)
    trade_date = _to_date_text(row.get("trade_date"))
    return _point(
        ts_code=ts_code,
        trade_time=trade_date,
        trade_date=trade_date,
        provider="tushare",
        frequency="daily",
        main_net=net,
        small_net=_net_amount(buy_sm, sell_sm),
        medium_net=_net_amount(buy_md, sell_md),
        big_net=_net_amount(buy_lg, sell_lg),
        super_big_net=_net_amount(buy_elg, sell_elg),
        buy_lg_amount=buy_lg,
        sell_lg_amount=sell_lg,
        buy_elg_amount=buy_elg,
        sell_elg_amount=sell_elg,
        net_mf_amount=net,
        raw=row,
    )


def _tushare_money_yuan(value: Any) -> float | None:
    number = _to_float(value)
    return float(moneyflow_to_yuan(number, provider="tushare")) if number is not None else None


def _net_amount(buy: float | None, sell: float | None) -> float | None:
    if buy is None or sell is None:
        return None
    return buy - sell

def _summary(points: list[dict[str, Any]]) -> dict[str, Any]:
    valid = [p for p in points if _to_float(p.get("main_net")) is not None]
    values = [_to_float(p.get("main_net")) or 0.0 for p in valid]
    positives = [p for p in valid if (_to_float(p.get("main_net")) or 0.0) > 0]
    negatives = [p for p in valid if (_to_float(p.get("main_net")) or 0.0) < 0]
    return {
        "count": len(valid),
        "main_net_total": round(sum(values), 4) if values else 0.0,
        "main_net_avg": round(mean(values), 4) if values else None,
        "positive": len(positives),
        "negative": len(negatives),
        "positive_rate": round(len(positives) / len(valid), 4) if valid else None,
        "latest": valid[-1] if valid else None,
        "top_inflow": sorted(valid, key=lambda p: _to_float(p.get("main_net")) or 0.0, reverse=True)[:10],
        "top_outflow": sorted(valid, key=lambda p: _to_float(p.get("main_net")) or 0.0)[:10],
    }


def _public_point_tree(
    points: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, dict[str, Any]]:
    """Copy internal/provider points through the public allowlist, then derive aliases."""

    public_points = [
        {field: point.get(field) for field in _PUBLIC_POINT_FIELDS}
        for point in points
    ]
    return (
        public_points,
        public_points[-1] if public_points else None,
        _summary(public_points),
    )


def _daily_point_priority(point: dict[str, Any]) -> tuple[int, int]:
    return (
        int(_to_float(point.get("main_net")) is not None),
        int(str(point.get("provider") or "").lower() == "tushare"),
    )


def _prefer_daily_point(existing: dict[str, Any] | None, candidate: dict[str, Any]) -> dict[str, Any]:
    if existing is None or _daily_point_priority(candidate) > _daily_point_priority(existing):
        return candidate
    return existing


def _cached_daily_points(
    ts_code: str,
    *,
    start_date: date | None,
    end_date: date | None,
    limit: int,
    expected_date_count: int | None = None,
) -> list[dict[str, Any]]:
    if expected_date_count is not None:
        business_limit = max(0, int(expected_date_count))
    else:
        business_limit = limit if limit > 0 else 60
    if business_limit == 0:
        return []
    try:
        rows = _TIMESCALE_STORE.list_stock_fund_flows(
            ts_code=ts_code,
            start=start_date,
            end=end_date,
            frequency="daily",
            limit=business_limit * _DAILY_CACHE_PROVIDERS_PER_DATE,
        )
    except Exception:
        return []
    by_date: dict[str, dict[str, Any]] = {}
    for row in rows:
        trade_date = _to_date_text(row.get("trade_date"))
        if trade_date is None:
            continue
        point = {
            **row,
            "trade_date": trade_date,
            "trade_time": _to_date_text(row.get("trade_time")) or trade_date,
            "time": trade_date,
            "raw": row.get("raw") or {},
        }
        if _to_float(point.get("main_net")) is None:
            point["source_quality"] = "partial"
        by_date[trade_date] = _prefer_daily_point(by_date.get(trade_date), point)
    points = [by_date[key] for key in sorted(by_date)]
    return points[-business_limit:]


def _daily_coverage_requirement(
    *,
    start_date: date | None,
    end_date: date | None,
    limit: int,
) -> dict[str, Any]:
    if start_date is not None and end_date is not None:
        params: dict[str, Any] = {"start_date": start_date, "end_date": end_date}
        limit_sql = ""
        if limit > 0:
            params["limit"] = int(limit)
            limit_sql = " LIMIT :limit"
        try:
            rows = fetch_all(
                f"""
                SELECT cal_date
                FROM trade_calendar
                WHERE exchange = 'SSE'
                  AND cal_date BETWEEN :start_date AND :end_date
                  AND is_open = 1
                ORDER BY cal_date DESC{limit_sql}
                """,
                params,
            )
        except Exception as exc:  # noqa: BLE001 - coverage unknown must fail closed
            error = capture_public_exception(
                logger,
                exc,
                category=FUND_FLOW_COVERAGE,
                context="fund_flow.trade_calendar_coverage",
            )
            return {
                "mode": "unknown",
                "error": {"provider": "trade_calendar", "error": error},
            }
        expected_dates = {
            value
            for row in rows
            if (value := _to_date_text(row.get("cal_date"))) is not None
        }
        return {"mode": "dates", "dates": expected_dates}
    if limit > 0:
        return {"mode": "count", "count": int(limit)}
    return {
        "mode": "unknown",
        "error": {"provider": "coverage", "error": public_error_message(FUND_FLOW_COVERAGE)},
    }


def _daily_coverage_status(
    points: list[dict[str, Any]],
    requirement: dict[str, Any],
) -> tuple[bool, str | None]:
    valid_dates = {
        trade_date
        for point in points
        if _to_float(point.get("main_net")) is not None
        if (trade_date := _to_date_text(point.get("trade_date"))) is not None
    }
    mode = requirement.get("mode")
    if mode == "dates":
        missing = sorted(set(requirement.get("dates") or set()) - valid_dates)
        if not missing:
            return True, None
        return False, public_error_message(FUND_FLOW_COVERAGE)
    if mode == "count":
        expected_count = int(requirement.get("count") or 0)
        if len(valid_dates) >= expected_count:
            return True, None
        return False, public_error_message(FUND_FLOW_COVERAGE)
    error = requirement.get("error") or {}
    return False, public_error_message(FUND_FLOW_COVERAGE) if not error else str(error.get("error"))


def _merge_daily_points(
    cached: list[dict[str, Any]],
    fresh: list[dict[str, Any]],
    *,
    start_date: date | None,
    end_date: date | None,
    limit: int,
    expected_dates: set[str] | None,
    preserve_valid_on_missing_fresh: bool = False,
) -> list[dict[str, Any]]:
    start_text = start_date.isoformat() if start_date is not None else None
    end_text = end_date.isoformat() if end_date is not None else None
    source_maps: list[dict[str, dict[str, Any]]] = []
    for source_points in (cached, fresh):
        source_by_date: dict[str, dict[str, Any]] = {}
        for point in source_points:
            trade_date = _to_date_text(point.get("trade_date"))
            if trade_date is None:
                continue
            if start_text is not None and trade_date < start_text:
                continue
            if end_text is not None and trade_date > end_text:
                continue
            if expected_dates is not None and trade_date not in expected_dates:
                continue
            normalized = {**point, "trade_date": trade_date}
            if _to_float(normalized.get("main_net")) is None:
                normalized["source_quality"] = "partial"
            source_by_date[trade_date] = _prefer_daily_point(source_by_date.get(trade_date), normalized)
        source_maps.append(source_by_date)

    by_date = dict(source_maps[0])
    for trade_date, fresh_point in source_maps[1].items():
        existing = by_date.get(trade_date)
        if (
            preserve_valid_on_missing_fresh
            and existing is not None
            and _to_float(existing.get("main_net")) is not None
            and _to_float(fresh_point.get("main_net")) is None
        ):
            continue
        by_date[trade_date] = fresh_point
    points = [by_date[key] for key in sorted(by_date)]
    return points[-limit:] if limit > 0 else points


def _historical_daily_response(
    *,
    ts_code: str,
    provider: str,
    source_quality: str,
    fallback_used: bool,
    cached: bool,
    points: list[dict[str, Any]],
    errors: list[dict[str, Any]],
    timescale_synced: int,
) -> dict[str, Any]:
    safe_errors = project_fund_flow_errors(errors) if errors else errors
    public_points, latest, summary = _public_point_tree(points)
    return {
        "ts_code": ts_code.upper(),
        "provider": provider,
        "frequency": "daily",
        "source_quality": source_quality,
        "fallback_used": fallback_used,
        "cached": cached,
        "points": public_points,
        "latest": latest,
        "summary": summary,
        "errors": safe_errors,
        "timescale_synced": timescale_synced,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }

def _cached_minute_points(ts_code: str, *, klt: int, limit: int) -> list[dict[str, Any]]:
    try:
        rows = _TIMESCALE_STORE.list_stock_fund_flow_minutes(
            ts_code=ts_code,
            klt=klt,
            limit=limit if limit > 0 else 240,
        )
    except Exception:
        return []
    points = []
    for row in rows:
        trade_time = row.get("trade_time")
        trade_time_text = trade_time.isoformat(timespec="minutes") if isinstance(trade_time, datetime) else str(trade_time or "")
        trade_time_text = trade_time_text.replace("T", " ")[:16] if trade_time_text else None
        trade_date = _to_date_text(row.get("trade_date") or trade_time_text)
        points.append(
            {
                **row,
                "time": trade_time_text,
                "trade_time": trade_time_text,
                "trade_date": trade_date,
                "raw": row.get("raw") or {},
            }
        )
    return sorted(points, key=lambda row: str(row.get("trade_time") or row.get("time") or ""))

def _persist_daily_points(points: list[dict[str, Any]], *, ts_code: str, provider: str) -> int:
    daily = [point for point in points if point.get("frequency") == "daily" and point.get("trade_date")]
    if not daily:
        return 0
    try:
        return _TIMESCALE_STORE.upsert_stock_fund_flows(
            daily,
            ingest_batch_id=f"stock_fund_flow:{provider}:{ts_code.upper()}:{datetime.now().isoformat(timespec='seconds')}",
        )
    except Exception:
        # 修复车B SF-4:持久化失败零日志→缓存表悄然停更、cached_after_upstream_error 兜底失效无从发现
        logger.warning("failed to persist daily fund flow ts_code=%s provider=%s rows=%s", ts_code, provider, len(daily), exc_info=True)
        return 0

def _persist_minute_points(points: list[dict[str, Any]], *, ts_code: str, klt: int, provider: str) -> int:
    minute = [
        {**point, "klt": int(klt)}
        for point in points
        if point.get("frequency") == "realtime_minute" and point.get("trade_time")
    ]
    if not minute:
        return 0
    try:
        return _TIMESCALE_STORE.upsert_stock_fund_flow_minutes(
            minute,
            ingest_batch_id=f"stock_fund_flow_minute:{provider}:{klt}:{ts_code.upper()}:{datetime.now().isoformat(timespec='seconds')}",
        )
    except Exception:
        # 修复车B SF-4:同上——分钟缓存表停更须有日志信号
        logger.warning("failed to persist minute fund flow ts_code=%s provider=%s klt=%s rows=%s", ts_code, provider, klt, len(minute), exc_info=True)
        return 0

def fetch_realtime_fund_flow(
    ts_code: str,
    *,
    klt: int = 1,
    limit: int = 0,
) -> dict[str, Any]:
    frequency: FundFlowFrequency = "daily" if int(klt) == 101 else "realtime_minute"
    try:
        raw = fetch_fund_flow(ts_code, klt=klt, limit=limit)  # type: ignore[arg-type]
    except Exception as exc:  # noqa: BLE001
        if frequency == "realtime_minute":
            cached = _cached_minute_points(ts_code, klt=int(klt), limit=limit)
            if cached:
                public_points, latest, summary = _public_point_tree(cached)
                error = capture_public_exception(
                    logger,
                    exc,
                    category=FUND_FLOW_SOURCE,
                    context="fund_flow.realtime_eastmoney",
                )
                return {
                    "ts_code": ts_code.upper(),
                    "provider": "eastmoney",
                    "frequency": frequency,
                    "source_quality": "cached_after_upstream_error",
                    "cached": True,
                    "points": public_points,
                    "latest": latest,
                    "main_net_sum": latest.get("main_net") if latest else None,
                    "summary": summary,
                    "timescale_synced": 0,
                    "error": error,
                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                }
        raise
    provider_error = raw.get("error")
    if provider_error not in (None, ""):
        logger.warning(
            "fund_flow provider soft-fail ts_code=%s klt=%s error=%s",
            ts_code.upper(),
            int(klt),
            provider_error,
        )
    points = [normalize_eastmoney_point(ts_code, row, frequency=frequency) for row in raw.get("points") or []]
    if frequency == "daily":
        timescale_synced = _persist_daily_points(points, ts_code=ts_code, provider="eastmoney")
    else:
        timescale_synced = _persist_minute_points(points, ts_code=ts_code, klt=int(klt), provider="eastmoney")
    public_points, latest, summary = _public_point_tree(points)
    out = {
        **{field: raw.get(field) for field in _PUBLIC_REALTIME_FIELDS},
        "provider": "eastmoney",
        "frequency": frequency,
        "source_quality": "realtime" if frequency == "realtime_minute" else "fallback",
        "points": public_points,
        "latest": latest,
        "main_net_sum": latest.get("main_net") if latest else None,
        "summary": summary,
        "timescale_synced": timescale_synced,
    }
    if provider_error not in (None, ""):
        out["error"] = public_error_message(FUND_FLOW_SOURCE)
    return out

def fetch_historical_daily_fund_flow(
    ts_code: str,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    limit: int = 60,
    prefer_tushare: bool = True,
    force_refresh: bool = False,
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    requirement = _daily_coverage_requirement(start_date=start_date, end_date=end_date, limit=limit)
    requirement_error = requirement.get("error")
    if requirement_error:
        errors.append(dict(requirement_error))
    expected_dates = set(requirement.get("dates") or set()) if requirement.get("mode") == "dates" else None
    expected_date_count = len(expected_dates) if expected_dates is not None and limit <= 0 else None
    cached_points = _cached_daily_points(
        ts_code,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        expected_date_count=expected_date_count,
    )
    cached_points = _merge_daily_points(
        [],
        cached_points,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        expected_dates=expected_dates,
    )
    cache_complete, _ = _daily_coverage_status(cached_points, requirement)
    cached_provider = str(cached_points[-1].get("provider") or "timescale") if cached_points else "timescale"

    # A successfully proven empty market window is complete even under force refresh;
    # there is no provider date to request and no cache row to trust as a shortcut.
    if requirement.get("mode") == "dates" and not expected_dates:
        return _historical_daily_response(
            ts_code=ts_code,
            provider=cached_provider,
            source_quality="cached",
            fallback_used=False,
            cached=True,
            points=[],
            errors=errors,
            timescale_synced=0,
        )
    if cache_complete and not force_refresh:
        return _historical_daily_response(
            ts_code=ts_code,
            provider=cached_provider,
            source_quality=str(cached_points[-1].get("source_quality") or "cached") if cached_points else "cached",
            fallback_used=False,
            cached=True,
            points=cached_points,
            errors=errors,
            timescale_synced=0,
        )

    tushare_points: list[dict[str, Any]] = []
    eastmoney_points: list[dict[str, Any]] = []
    timescale_synced = 0
    if prefer_tushare:
        try:
            rows = config_service.make_system_tushare_client().get_moneyflow(
                ts_code=ts_code,
                start_date=start_date,
                end_date=end_date,
            )
            tushare_points = [normalize_tushare_moneyflow_row(ts_code, row) for row in rows]
        except Exception as exc:  # noqa: BLE001
            error = capture_public_exception(
                logger,
                exc,
                category=FUND_FLOW_SOURCE,
                context="fund_flow.historical_tushare",
            )
            errors.append({"provider": "tushare", "error": error})
        tushare_points = _merge_daily_points(
            [],
            tushare_points,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            expected_dates=expected_dates,
        )
        if tushare_points:
            timescale_synced += _persist_daily_points(tushare_points, ts_code=ts_code, provider="tushare")

    fresh_points = _merge_daily_points(
        eastmoney_points,
        tushare_points,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        expected_dates=expected_dates,
        preserve_valid_on_missing_fresh=True,
    )
    coverage_points = fresh_points if force_refresh else _merge_daily_points(
        cached_points,
        fresh_points,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        expected_dates=expected_dates,
    )
    coverage_complete, _ = _daily_coverage_status(coverage_points, requirement)

    if not coverage_complete:
        try:
            raw = fetch_fund_flow(ts_code, klt=101, limit=max(limit, 30))
            eastmoney_points = [
                normalize_eastmoney_point(ts_code, row, frequency="daily")
                for row in raw.get("points") or []
            ]
        except Exception as exc:  # noqa: BLE001
            error = capture_public_exception(
                logger,
                exc,
                category=FUND_FLOW_SOURCE,
                context="fund_flow.historical_eastmoney",
            )
            errors.append({"provider": "eastmoney", "error": error})
        eastmoney_points = _merge_daily_points(
            [],
            eastmoney_points,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            expected_dates=expected_dates,
        )
        if eastmoney_points:
            timescale_synced += _persist_daily_points(eastmoney_points, ts_code=ts_code, provider="eastmoney")

    # Eastmoney fills Tushare's missing same-date point; the combined fresh set
    # then wins over cached rows, including when the refreshed value is missing.
    fresh_points = _merge_daily_points(
        eastmoney_points,
        tushare_points,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        expected_dates=expected_dates,
        preserve_valid_on_missing_fresh=True,
    )
    points = _merge_daily_points(
        cached_points,
        fresh_points,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        expected_dates=expected_dates,
    )
    coverage_points = fresh_points if force_refresh else points
    coverage_complete, coverage_error = _daily_coverage_status(coverage_points, requirement)
    if not coverage_complete:
        errors.append({"provider": "coverage", "error": coverage_error or public_error_message(FUND_FLOW_COVERAGE)})

    fresh_providers = {str(point.get("provider") or "") for point in fresh_points}
    if fresh_points:
        provider = str(fresh_points[-1].get("provider") or ("tushare" if tushare_points else "eastmoney"))
    else:
        provider = cached_provider if cached_points else ("tushare" if prefer_tushare else "eastmoney")
    fallback_used = bool(prefer_tushare and "eastmoney" in fresh_providers)
    if not coverage_complete:
        source_quality = "partial"
    else:
        source_quality = "fallback" if fallback_used or provider == "eastmoney" else "primary"
    return _historical_daily_response(
        ts_code=ts_code,
        provider=provider,
        source_quality=source_quality,
        fallback_used=fallback_used,
        cached=bool(cached_points) if not coverage_complete else False,
        points=points,
        errors=errors,
        timescale_synced=timescale_synced,
    )
