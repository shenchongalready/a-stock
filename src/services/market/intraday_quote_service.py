"""Intraday minute quote service for stocks and major A-share indices."""
from __future__ import annotations

import gzip
import json
import logging
import re
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Any
from urllib import parse
from zoneinfo import ZoneInfo

from src.config.live_cache_config import INTRADAY_QUOTE_CACHE_TTL_SECONDS
from src.infrastructure.cache import cache_key
from src.infrastructure.http_client import get_shared_http_client
from src.infrastructure.shared_live_cache import load_live_success
from src.services.market.market_data_service import list_daily_quotes
from src.services.providers.tencent_quote_service import fetch_realtime_quote
from src.services.shared.ts_code import code_to_ts_code
from src.utils.coercion import to_float_tv as _to_float
from src.utils.market_units import vwap_from_amount_vol

logger = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

SINA_MINLINE_URL = "https://quotes.sina.cn/cn/api/openapi.php/CN_MinlineService.getMinlineData?symbol={symbol}"
SINA_KLINE_URL = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?symbol={symbol}&scale=1&ma=no&datalen=520"
TENCENT_MINUTE_URL = "https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={symbol}"

SUPPORTED_INDEX_CODES = {"000001.SH", "399001.SZ", "399006.SZ"}
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_TODAY_SOURCE_PRIORITY = {
    "sina_kline": 1,
    "tencent_minute": 2,
    "sina_minline": 3,
}


def fetch_intraday_quote(ts_code: str) -> dict[str, Any]:
    normalized = _normalize_ts_code(ts_code)
    symbol = _to_vendor_symbol(normalized)
    if symbol is None:
        raise ValueError("unsupported ts_code; expected 000001.SZ/600000.SH or supported indices")
    loaded = load_live_success(
        cache_key("intraday_quote", normalized),
        lambda: _fetch_intraday_quote_uncached(normalized, symbol),
        ttl_seconds=INTRADAY_QUOTE_CACHE_TTL_SECONDS,
        is_success=lambda value: isinstance(value, dict)
        and bool(value.get("today_points") or value.get("previous_points")),
    )
    return dict(loaded.value) if isinstance(loaded.value, dict) else {}


def _fetch_intraday_quote_uncached(normalized: str, symbol: str) -> dict[str, Any]:
    source_notes: list[str] = []
    kline_rows = _safe_fetch_sina_kline(symbol, source_notes)
    raw_grouped = _group_sina_kline_rows(kline_rows, is_index=_is_index(normalized))
    grouped: dict[date, list[dict[str, Any]]] = {}
    candidates: list[tuple[date, int, str, list[dict[str, Any]]]] = []
    for candidate_date, points in raw_grouped.items():
        if not _valid_candidate_date(candidate_date):
            source_notes.append(f"sina_kline_invalid_date_discarded:{candidate_date.isoformat()}")
            continue
        if points:
            grouped[candidate_date] = points
            candidates.append(
                (candidate_date, _TODAY_SOURCE_PRIORITY["sina_kline"], "sina_kline", points)
            )

    sina_points, sina_date = _safe_fetch_sina_minline(symbol, source_notes=source_notes)
    _append_dated_candidate(
        candidates,
        points=sina_points,
        candidate_date=sina_date,
        source="sina_minline",
        source_notes=source_notes,
    )
    tencent_points, tencent_date = _safe_fetch_tencent_minute(symbol, source_notes)
    _append_dated_candidate(
        candidates,
        points=tencent_points,
        candidate_date=tencent_date,
        source="tencent_minute",
        source_notes=source_notes,
    )

    trade_date: date | None = None
    today_points: list[dict[str, Any]] = []
    if candidates:
        trade_date, _priority, selected_source, today_points = max(
            candidates,
            key=lambda candidate: (candidate[0], candidate[1]),
        )
        source_notes.append(f"today_points_from_{selected_source}")

    previous_dates = [candidate_date for candidate_date in grouped if trade_date and candidate_date < trade_date]
    previous_trade_date = max(previous_dates) if previous_dates else None
    previous_points = grouped.get(previous_trade_date) if previous_trade_date else []
    prev_close = _resolve_prev_close(normalized, trade_date=trade_date, previous_points=previous_points or [])

    return {
        "ts_code": normalized,
        "trade_date": trade_date.isoformat() if trade_date else None,
        "prev_trade_date": previous_trade_date.isoformat() if previous_trade_date else None,
        "prev_close": prev_close,
        "today_points": today_points,
        "previous_points": previous_points or [],
        "source": {
            "primary": "sina_minline+sina_1m_kline",
            "fallback": "tencent_minute",
            "notes": source_notes,
        },
        "fetched_at": _shanghai_wall_clock_iso(),
    }


def _append_dated_candidate(
    candidates: list[tuple[date, int, str, list[dict[str, Any]]]],
    *,
    points: list[dict[str, Any]],
    candidate_date: date | None,
    source: str,
    source_notes: list[str],
) -> None:
    if not points:
        return
    if candidate_date is None:
        source_notes.append(f"{source}_undated_discarded:no_response_date")
        return
    if not _valid_candidate_date(candidate_date):
        source_notes.append(f"{source}_invalid_date_discarded:{candidate_date.isoformat()}")
        return
    candidates.append((candidate_date, _TODAY_SOURCE_PRIORITY[source], source, points))


def _valid_candidate_date(candidate_date: date, *, now: datetime | None = None) -> bool:
    current_utc = now or datetime.now(UTC)
    shanghai_business_date = current_utc.astimezone(_SHANGHAI_TZ).date()
    return candidate_date <= shanghai_business_date


def _shanghai_wall_clock_iso(*, now: datetime | None = None) -> str:
    current_utc = now or datetime.now(UTC)
    shanghai_wall_clock = current_utc.astimezone(_SHANGHAI_TZ).replace(tzinfo=None)
    return shanghai_wall_clock.isoformat(timespec="seconds")


def _normalize_ts_code(value: str) -> str:
    code = str(value or "").strip().upper()
    if re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", code):
        return code
    if re.fullmatch(r"(SH|SZ|BJ)\d{6}", code):
        return f"{code[2:]}.{code[:2]}"
    if re.fullmatch(r"\d{6}", code):
        return code_to_ts_code(code)  # ST-2:裸码走 shared(旧无 BJ 变体·盲 9→SH 修)
    return code


def _to_vendor_symbol(ts_code: str) -> str | None:
    if not re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", ts_code):
        return None
    code, suffix = ts_code.split(".", 1)
    if suffix == "SH":
        return f"sh{code}"
    if suffix == "SZ":
        return f"sz{code}"
    return None


def _is_index(ts_code: str) -> bool:
    return ts_code in SUPPORTED_INDEX_CODES


def _http_get_text(url: str, *, timeout: int = 8) -> str:
    response = get_shared_http_client().request(
        "GET",
        url,
        headers={
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Encoding": "gzip",
            "Referer": "https://finance.sina.com.cn/",
        },
        timeout=timeout,
    )
    raw = response.content
    if response.headers.get("Content-Encoding", "").lower() == "gzip" and raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _safe_fetch_sina_kline(symbol: str, source_notes: list[str]) -> list[dict[str, Any]]:
    try:
        return _fetch_sina_kline(symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("sina 1m kline failed symbol=%s err=%s", symbol, exc)
        source_notes.append(f"sina_kline_failed:{str(exc)[:120]}")
        return []


def _fetch_sina_kline(symbol: str) -> list[dict[str, Any]]:
    text = _http_get_text(SINA_KLINE_URL.format(symbol=parse.quote(symbol)))
    payload = json.loads(text)
    return payload if isinstance(payload, list) else []


def _safe_fetch_sina_minline(
    symbol: str,
    *,
    source_notes: list[str],
) -> tuple[list[dict[str, Any]], date | None]:
    try:
        return _fetch_sina_minline(symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("sina minline failed symbol=%s err=%s", symbol, exc)
        source_notes.append(f"sina_minline_failed:{str(exc)[:120]}")
        return [], None


def _fetch_sina_minline(symbol: str) -> tuple[list[dict[str, Any]], date | None]:
    text = _http_get_text(SINA_MINLINE_URL.format(symbol=parse.quote(symbol)))
    payload = json.loads(text)
    result = (payload.get("result") or {}) if isinstance(payload, dict) else {}
    data = result.get("data") if isinstance(result, dict) else None
    rows = data if isinstance(data, list) else []
    response_date = _date_from_minline_mapping(payload) or _date_from_minline_mapping(result)
    dated_points: dict[date, list[dict[str, Any]]] = defaultdict(list)
    undated_points: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        time_text, embedded_date = _minline_time_and_date(row.get("m"))
        row_date = response_date or _date_from_minline_mapping(row) or embedded_date
        point = _point(
            time_text=time_text,
            price=_to_float(row.get("p")),
            avg_price=_to_float(row.get("avg_p")),
            volume=_to_float(row.get("v")),
            amount=None,
        )
        if point:
            if row_date is None:
                undated_points.append(point)
            else:
                dated_points[row_date].append(point)
    if dated_points:
        latest_date = max(dated_points)
        return dated_points[latest_date], latest_date
    return undated_points, None


def _date_from_minline_mapping(value: Any) -> date | None:
    if not isinstance(value, dict):
        return None
    for key in ("trade_date", "date", "day", "d"):
        raw = value.get(key)
        parsed_datetime = _parse_datetime(raw)
        parsed_date = parsed_datetime.date() if parsed_datetime else _parse_compact_date(raw)
        if parsed_date is not None:
            return parsed_date
    return None


def _minline_time_and_date(value: Any) -> tuple[str, date | None]:
    text = str(value or "").strip()
    parsed_datetime = _parse_datetime(text)
    if parsed_datetime is not None:
        return parsed_datetime.strftime("%H:%M:%S"), parsed_datetime.date()
    compact = re.fullmatch(r"(\d{8})[ T]?(\d{4}|\d{2}:\d{2}(?::\d{2})?)", text)
    if compact:
        time_text = compact.group(2)
        return time_text, _parse_compact_date(compact.group(1))
    return text, None


def _safe_fetch_tencent_minute(symbol: str, source_notes: list[str]) -> tuple[list[dict[str, Any]], date | None]:
    try:
        return _fetch_tencent_minute(symbol)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tencent minute failed symbol=%s err=%s", symbol, exc)
        source_notes.append(f"tencent_minute_failed:{str(exc)[:120]}")
        return [], None


def _fetch_tencent_minute(symbol: str) -> tuple[list[dict[str, Any]], date | None]:
    text = _http_get_text(TENCENT_MINUTE_URL.format(symbol=parse.quote(symbol)))
    payload = json.loads(text)
    data = (((payload or {}).get("data") or {}).get(symbol) or {}).get("data") or {}
    rows = data.get("data") or []
    points: list[dict[str, Any]] = []
    previous_cum_volume: float | None = None
    for row in rows:
        if not isinstance(row, str):
            continue
        parts = row.split()
        if len(parts) < 3:
            continue
        cum_volume = _to_float(parts[2])
        minute_volume = None
        if cum_volume is not None:
            minute_volume = cum_volume if previous_cum_volume is None else max(cum_volume - previous_cum_volume, 0)
            previous_cum_volume = cum_volume
        amount = _to_float(parts[3]) if len(parts) > 3 else None
        avg_price = _weighted_avg_from_cumulative(cum_volume, amount)
        point = _point(
            time_text=parts[0],
            price=_to_float(parts[1]),
            avg_price=avg_price,
            volume=minute_volume,
            amount=amount,
        )
        if point:
            points.append(point)
    latest_date = data.get("date") or data.get("qt", {}).get("date")
    parsed_date = _parse_compact_date(latest_date)
    return points, parsed_date


def _group_sina_kline_rows(rows: list[dict[str, Any]], *, is_index: bool) -> dict[date, list[dict[str, Any]]]:
    grouped_raw: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            continue
        dt = _parse_datetime(row.get("day"))
        if not dt:
            continue
        grouped_raw[dt.date()].append(row)

    grouped: dict[date, list[dict[str, Any]]] = {}
    for trade_date, items in grouped_raw.items():
        items.sort(key=lambda item: str(item.get("day") or ""))
        cum_volume = 0.0
        cum_amount = 0.0
        points: list[dict[str, Any]] = []
        for item in items:
            dt = _parse_datetime(item.get("day"))
            if not dt:
                continue
            price = _to_float(item.get("close"))
            volume = _to_float(item.get("volume"))
            amount = _to_float(item.get("amount"))
            if volume is not None:
                cum_volume += volume
            if amount is not None:
                cum_amount += amount
            avg_price = price if is_index else _weighted_avg_from_cumulative(cum_volume, cum_amount)
            point = _point(
                time_text=dt.strftime("%H:%M:%S"),
                price=price,
                avg_price=avg_price,
                volume=volume,
                amount=amount,
            )
            if point:
                points.append(point)
        grouped[trade_date] = points
    return grouped


def _weighted_avg_from_cumulative(cum_volume_shares: float | None, cum_amount_yuan: float | None) -> float | None:
    if cum_volume_shares in (None, 0) or cum_amount_yuan in (None, 0):
        return None
    average = vwap_from_amount_vol(cum_amount_yuan, cum_volume_shares, market="native")
    return round(average, 4) if average is not None else None


def _resolve_prev_close(ts_code: str, *, trade_date: date | None, previous_points: list[dict[str, Any]]) -> float | None:
    for row in list_daily_quotes(ts_code, limit=5):
        row_date = _parse_date(row.get("trade_date"))
        if trade_date and row_date == trade_date:
            value = _to_float(row.get("pre_close"))
            if value is not None:
                return value
    quote = fetch_realtime_quote(ts_code) or {}
    value = _to_float(quote.get("pre_close")) if isinstance(quote, dict) else None
    if value is not None:
        return value
    if previous_points:
        return _to_float(previous_points[-1].get("price"))
    return None


def _point(
    *,
    time_text: str,
    price: float | None,
    avg_price: float | None,
    volume: float | None,
    amount: float | None,
) -> dict[str, Any] | None:
    time_value = _normalize_time(time_text)
    if not time_value or price is None:
        return None
    return {
        "time": time_value,
        "price": round(price, 4),
        "avg_price": round(avg_price if avg_price is not None else price, 4),
        "volume": int(volume) if volume is not None else None,
        "amount": amount,
    }


def _normalize_time(value: str) -> str | None:
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}", text):
        return f"{text[:2]}:{text[2:]}:00"
    if re.fullmatch(r"\d{2}:\d{2}", text):
        return f"{text}:00"
    if re.fullmatch(r"\d{2}:\d{2}:\d{2}", text):
        return text
    return None


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(str(value)[:19], fmt)
        except ValueError:
            continue
    return None


def _parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(str(value)[:10], fmt).date()
        except ValueError:
            continue
    return None


def _parse_compact_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if re.fullmatch(r"\d{6}", text):
        return datetime.strptime(f"20{text}", "%Y%m%d").date()
    return _parse_date(text)
