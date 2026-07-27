"""Market dragon-tiger list and industry fund-flow service."""
from __future__ import annotations

import logging
import re
import urllib.parse
from datetime import date, datetime, timedelta
from html import unescape
from typing import Any

from src.config.live_cache_config import INDUSTRY_FUND_FLOW_LIVE_CACHE_TTL_SECONDS
from src.infrastructure.cache import cache_key, get_json as cache_get_json, set_json as cache_set_json
from src.infrastructure.http_client import get_shared_http_client
from src.infrastructure.postgres import fetch_page
from src.infrastructure.shared_live_cache import load_live_success
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.providers.eastmoney_client_service import eastmoney_datacenter, eastmoney_get_json, extract_datacenter_rows
from src.services.providers.ths_industry_fund_flow_service import fetch_ths_industry_fund_flow
from src.utils.coercion import to_float_loose_dash as _to_float

logger = logging.getLogger(__name__)

INDUSTRY_URL = "https://push2.eastmoney.com/api/qt/clist/get"
STOCKSTAR_INDUSTRY_URL = "https://quote.stockstar.com/cashflow/industry/"


_SUMMARY_FETCH_PAGE_SIZE = 500  # 每页拉够、减少节流翻页次数(远超单日上榜量)
_SUMMARY_MAX_PAGES = 40  # 安全上限(500×40=20000·远超任意窗口上榜量),防翻页失控


def _fetch_all_billboard_rows(filter_str: str) -> list[dict[str, Any]]:
    """真分页拉**全窗口**龙虎榜——修「只首页 50、重日漏 >50 上榜股」完整性 bug。

    用 result.pages 精确停;无则按「本页 < page_size」停;_SUMMARY_MAX_PAGES 兜底。每页走 eastmoney_datacenter
    (带 Part B 节流·串行)。
    """
    all_rows: list[dict[str, Any]] = []
    for page in range(1, _SUMMARY_MAX_PAGES + 1):
        payload = eastmoney_datacenter(
            "RPT_DAILYBILLBOARD_DETAILS",
            filter=filter_str,
            sort_columns="TRADE_DATE,BILLBOARD_NET_AMT",
            sort_types="-1,-1",
            page_size=_SUMMARY_FETCH_PAGE_SIZE,
            page_number=page,
            referer="https://data.eastmoney.com/stock/tradedetail.html",
        )
        rows = extract_datacenter_rows(payload)
        all_rows.extend(rows)
        pages = (payload.get("result") or {}).get("pages") if isinstance(payload, dict) else None
        if pages is not None:
            if page >= int(pages):
                break
        elif len(rows) < _SUMMARY_FETCH_PAGE_SIZE:
            break
    return all_rows


def fetch_dragon_tiger(*, days_back: int = 5, page_size: int = 50, prefer_cache: bool = False) -> dict[str, Any]:
    if prefer_cache:
        cached = _cached_dragon_tiger(days_back=days_back, page_size=page_size)
        if cached["items"]:
            return cached

    end = datetime.now()
    begin = end - timedelta(days=days_back)
    filter_str = f'(TRADE_DATE>=\'{begin.strftime("%Y-%m-%d")}\')(TRADE_DATE<=\'{end.strftime("%Y-%m-%d")}\')'
    try:
        rows = _fetch_all_billboard_rows(filter_str)  # 真分页拉全窗口(修完整性 bug)
    except Exception as exc:  # noqa: BLE001
        cached = _cached_dragon_tiger(days_back=days_back, page_size=page_size)
        if cached["items"]:
            cached["source_quality"] = "cached_after_upstream_error"
            cached["error"] = str(exc)[:200]
            return cached
        return {
            "items": [],
            "trade_date": None,
            "error": str(exc)[:200],
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
        }
    items: list[dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "ts_code": r.get("SECUCODE") or r.get("SECURITY_CODE"),
                "name": r.get("SECURITY_NAME_ABBR"),
                "trade_date": r.get("TRADE_DATE"),
                "close": _to_float(r.get("CLOSE_PRICE")),
                "pct_chg": _to_float(r.get("CHANGE_RATE")),
                "net_buy_amt": _to_float(r.get("BILLBOARD_NET_AMT") or r.get("NET_BUY_AMT")),
                "buy_amt": _to_float(r.get("BILLBOARD_BUY_AMT") or r.get("BUY_AMT")),
                "sell_amt": _to_float(r.get("BILLBOARD_SELL_AMT") or r.get("SELL_AMT")),
                "turnover": _to_float(r.get("TURNOVERRATE")),
                "reason": r.get("EXPLANATION"),
                "explanation": r.get("EXPLANATION"),
                "raw": r,
            }
        )
    latest = items[0]["trade_date"] if items else None
    timescale_synced = _persist_dragon_tiger(items)  # **持久化全窗口全部**(修 sync 漏 >50)
    for item in items:
        item.pop("raw", None)
    # 展示切片保 page_size 语义(API 显示);total=真拉全的完整条数(前端知全量)。
    display = items[: int(page_size)] if page_size and int(page_size) > 0 else items
    return {
        "items": display,
        "total": len(items),
        "trade_date": latest,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "provider": "eastmoney",
        "source_quality": "live",
        "timescale_synced": timescale_synced,
    }


def fetch_dragon_tiger_by_ts_code(
    *,
    ts_code: str,
    days_back: int = 30,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    normalized = _normalize_ts_code(ts_code)
    if not normalized:
        raise ValueError("ts_code is required")
    end = date.today()
    start = end - timedelta(days=max(1, int(days_back)))
    params = {"ts_code": normalized, "provider": "eastmoney", "start": start, "end": end}
    page = fetch_page(
        """
        SELECT trade_date, ts_code, provider, name, close,
               pct_chg, net_buy_amt, buy_amt, sell_amt, turnover,
               reason, raw
        FROM ts_dragon_tiger_details
        WHERE provider = :provider
          AND ts_code = :ts_code
          AND trade_date BETWEEN :start AND :end
        ORDER BY trade_date DESC, ABS(COALESCE(net_buy_amt, 0)) DESC
        LIMIT :limit OFFSET :offset
        """,
        """
        SELECT COUNT(*)
        FROM ts_dragon_tiger_details
        WHERE provider = :provider
          AND ts_code = :ts_code
          AND trade_date BETWEEN :start AND :end
        """,
        params,
        limit=limit,
        offset=offset,
        max_limit=200,
    )
    items = [_dragon_tiger_item_from_row(row) for row in page["rows"]]
    return {
        "items": items,
        "total": page["total"],
        "limit": page["limit"],
        "offset": page["offset"],
        "ts_code": normalized,
        "trade_date": items[0]["trade_date"] if items else None,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "provider": "eastmoney",
        "source": "ts_dragon_tiger_details",
        "source_quality": "timescale_cache" if items else "empty_cache",
    }


def _parse_industry(diff: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if isinstance(diff, list):
        rows = diff
    elif isinstance(diff, dict):
        rows = [v for _, v in sorted(diff.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 0)]
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "code": r.get("f12"),
                "name": r.get("f14"),
                "pct_chg": _to_float(r.get("f3")),
                "main_net_amt": _to_float(r.get("f62")),
                "main_net_pct": _to_float(r.get("f184")),
                "super_big_net": _to_float(r.get("f66")),
                "leader_name": r.get("f128") or None,
            }
        )
    return out


def _http_get_stockstar_html() -> str:
    return get_shared_http_client().get_text(
        STOCKSTAR_INDUSTRY_URL,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://quote.stockstar.com/",
        },
        timeout=12,
        encoding="gb2312",
        errors="replace",
    )


def _parse_stockstar_industry(html: str, *, page_size: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for match in re.finditer(r"<tr><td>(?P<rank>\d+)</td>(?P<body>.*?)</tr>", html, flags=re.S):
        body = match.group("body")
        name_match = re.search(r'<a href="/cashflow/stock/[^"]+">(?P<name>.*?)</a>', body, flags=re.S)
        if not name_match:
            continue
        cells = re.findall(r'<td[^>]*>(.*?)</td>', body, flags=re.S)
        if len(cells) < 4:
            continue
        values = [
            _to_float(re.sub(r"<.*?>", "", unescape(cell)).strip())
            for cell in cells
        ]
        code_match = re.search(r"/cashflow/stock/day1_(?P<code>[A-Z])_", body)
        rows.append(
            {
                "code": code_match.group("code") if code_match else f"stockstar-{match.group('rank')}",
                "name": re.sub(r"\s+", "", unescape(name_match.group("name"))),
                "pct_chg": None,
                "main_net_amt": values[1] * 10000 if len(values) > 1 and values[1] is not None else None,
                "main_net_pct": None,
                "super_big_net": values[3] * 10000 if len(values) > 3 and values[3] is not None else None,
                "leader_name": None,
            }
        )
        if len(rows) >= page_size:
            break
    return rows


# FUNDFLOW-CHAIN(2026-07-15·台账「行业资金流备胎源探针」裁定):四级链
# clist(主·东财全口径)→ ths hyzjl(一备·净额原义≠东财主力净额·degraded_semantics)→
# stockstar(末备·缺字段 null 不补造)→ last-good cache(终兜底·stale_cache·绝不拿第三方
# 冒充东财口径)。cache 只在 clist 成功时写(=严格东财口径的 last-good)。
_FUND_FLOW_LAST_GOOD_TTL_SECONDS = 24 * 3600
_FUND_FLOW_LAST_GOOD_KEY = cache_key("industry_fund_flow", "last_good")


def _store_fund_flow_last_good(result: dict[str, Any]) -> None:
    cache_set_json(
        _FUND_FLOW_LAST_GOOD_KEY,
        {"items": result.get("items") or [], "fetched_at": result.get("fetched_at")},
        ttl_seconds=_FUND_FLOW_LAST_GOOD_TTL_SECONDS,
    )


def _load_fund_flow_last_good() -> dict[str, Any] | None:
    read = cache_get_json(_FUND_FLOW_LAST_GOOD_KEY)
    if not read.hit or not isinstance(read.value, dict):
        return None
    return read.value


def fetch_industry_fund_flow(*, page_size: int = 30, strict_eastmoney: bool = False) -> dict[str, Any]:
    """Read a fresh shared live result, otherwise execute the unchanged fallback chain."""
    loaded = load_live_success(
        cache_key("industry_fund_flow", "live", int(page_size)),
        lambda: _fetch_industry_fund_flow_uncached(
            page_size=page_size,
            strict_eastmoney=strict_eastmoney,
        ),
        ttl_seconds=INDUSTRY_FUND_FLOW_LIVE_CACHE_TTL_SECONDS,
        is_success=lambda value: isinstance(value, dict)
        and value.get("source_quality") == "live"
        and bool(value.get("items")),
    )
    return dict(loaded.value) if isinstance(loaded.value, dict) else {}


def _fetch_industry_fund_flow_uncached(*, page_size: int = 30, strict_eastmoney: bool = False) -> dict[str, Any]:
    """行业资金流四级降级链。strict_eastmoney=True:需严格东财口径的调用方——clist 失败
    直接走 last-good cache(跳第三方备胎·净额口径不可混)。"""
    params = {
        "pn": "1",
        "pz": str(page_size),
        "po": "1",
        "fltt": "2",
        "invt": "2",
        "fid": "f184",
        "fs": "m:90+t:2",
        "fields": "f12,f14,f3,f62,f184,f66,f128",
        "_": str(int(datetime.now().timestamp() * 1000)),
    }
    url = INDUSTRY_URL + "?" + urllib.parse.urlencode(params, safe="+")
    errors: list[str] = []
    try:
        payload = eastmoney_get_json(url, referer="https://data.eastmoney.com/")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"eastmoney: {str(exc)[:160]}")
    else:
        diff = (payload.get("data") or {}).get("diff")
        items = _parse_industry(diff) if diff else []
        items.sort(key=lambda r: r.get("main_net_pct") or 0, reverse=True)
        result = {
            "items": items,
            "source": "eastmoney_push2",
            "source_quality": "live",
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
        }
        _store_fund_flow_last_good(result)  # 严格口径 last-good 只存东财成功态
        return result

    if not strict_eastmoney:
        # 一备:同花顺 hyzjl(净额原义·main_net_pct/super_big_net 恒 null 不补造)
        try:
            items = fetch_ths_industry_fund_flow(page_size=page_size)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"ths_hyzjl: {str(exc)[:160]}")
        else:
            if items:
                return {
                    "items": items,
                    "source": "ths_hyzjl",
                    "source_quality": "degraded_semantics",
                    "error": "; ".join(errors) if errors else None,
                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                }
        # 末备:stockstar(现逻辑保留·缺字段恒 null)
        try:
            items = _parse_stockstar_industry(_http_get_stockstar_html(), page_size=page_size)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"stockstar: {str(exc)[:160]}")
            items = []
        if items:
            return {
                "items": items,
                "source": "stockstar_fallback",
                "source_quality": "degraded_semantics",
                "error": "; ".join(errors) if errors else None,
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
            }

    # 终兜底:last-good cache(东财口径陈旧值·fetched_at=当时抓取时刻·诚实标 stale)
    cached = _load_fund_flow_last_good()
    if cached is not None and cached.get("items"):
        return {
            "items": cached["items"],
            "source": "eastmoney_push2",
            "source_quality": "stale_cache",
            "error": "; ".join(errors) if errors else None,
            "fetched_at": cached.get("fetched_at"),
        }
    return {
        "items": [],
        "source": "none",
        "source_quality": "unavailable",
        "error": "; ".join(errors) if errors else None,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }


def _cached_dragon_tiger(*, days_back: int, page_size: int) -> dict[str, Any]:
    end = date.today()
    start = end - timedelta(days=max(1, days_back))
    try:
        rows = TimescaleHistoricalStore().list_dragon_tiger_details(start=start, end=end, limit=page_size)
    except Exception as exc:  # noqa: BLE001
        logger.debug("dragon tiger cache unavailable: %s", exc)
        rows = []
    items: list[dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "ts_code": row.get("ts_code"),
                "name": row.get("name"),
                "trade_date": _iso_date(row.get("trade_date")),
                "close": _to_float(row.get("close")),
                "pct_chg": _to_float(row.get("pct_chg")),
                "net_buy_amt": _to_float(row.get("net_buy_amt")),
                "buy_amt": _to_float(row.get("buy_amt")),
                "sell_amt": _to_float(row.get("sell_amt")),
                "turnover": _to_float(row.get("turnover")),
                "reason": row.get("reason"),
                "explanation": row.get("reason"),
                "cached": True,
            }
        )
    return {
        "items": items,
        "trade_date": items[0]["trade_date"] if items else None,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "provider": "eastmoney",
        "source_quality": "timescale_cache" if items else "empty_cache",
        "cached": bool(items),
    }


def _dragon_tiger_item_from_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "ts_code": row.get("ts_code"),
        "name": row.get("name"),
        "trade_date": _iso_date(row.get("trade_date")),
        "close": _to_float(row.get("close")),
        "pct_chg": _to_float(row.get("pct_chg")),
        "net_buy_amt": _to_float(row.get("net_buy_amt")),
        "buy_amt": _to_float(row.get("buy_amt")),
        "sell_amt": _to_float(row.get("sell_amt")),
        "turnover": _to_float(row.get("turnover")),
        "reason": row.get("reason"),
        "explanation": row.get("reason"),
        "cached": True,
    }


def _persist_dragon_tiger(items: list[dict[str, Any]]) -> int:
    payload = []
    for item in items:
        trade_date = _to_date(item.get("trade_date"))
        ts_code = item.get("ts_code")
        if not trade_date or not ts_code:
            continue
        payload.append(
            {
                **item,
                "trade_date": trade_date,
                "provider": "eastmoney",
                "raw": item.get("raw") or {},
            }
        )
    if not payload:
        return 0
    try:
        return TimescaleHistoricalStore().upsert_dragon_tiger_details(
            payload,
            ingest_batch_id=f"dragon-tiger-{datetime.now().isoformat(timespec='seconds')}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("persist dragon tiger failed: %s", exc)
        return 0


def _to_date(value: object) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if value is None:
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    for candidate, fmt in ((text[:10], "%Y-%m-%d"), (text[:10], "%Y/%m/%d"), (text[:8], "%Y%m%d")):
        try:
            return datetime.strptime(candidate, fmt).date()
        except ValueError:
            continue
    return None


def _normalize_ts_code(value: object) -> str:
    return str(value or "").strip().upper()


def _iso_date(value: object) -> str | None:
    parsed = _to_date(value)
    return parsed.isoformat() if parsed else None
