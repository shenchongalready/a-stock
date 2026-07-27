"""Capital-layer signals from Eastmoney datacenter.

These are not fundamentals in the financial-statement sense. They are capital,
ownership and trading-pressure signals useful for stock reports:
- margin trading balance
- block trades
- shareholder account count
- dividend history
- share unlock warnings
"""
from __future__ import annotations

import urllib.parse
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from src.config import scoring_constants as scoring
from src.services.providers.eastmoney_client_service import (
    eastmoney_datacenter,
    eastmoney_get_json,
    extract_datacenter_rows,
    normalize_ts_code,
    ts_code_to_symbol,
)


_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def _to_float(value: Any) -> float | None:
    if value in (None, "", "-", "--"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except Exception:
        return None


def _to_int(value: Any) -> int | None:
    num = _to_float(value)
    return int(num) if num is not None else None


def _pick(row: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in row and row.get(name) not in (None, ""):
            return row.get(name)
    lower = {str(k).lower(): v for k, v in row.items()}
    for name in names:
        value = lower.get(name.lower())
        if value not in (None, ""):
            return value
    return None


def _date_str(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return str(value)[:10]


def _shanghai_today() -> date:
    return datetime.now(_SHANGHAI_TZ).date()


def _valid_unlock_date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _try_datacenter_reports(
    reports: list[dict[str, Any]],
    *,
    page_size: int,
) -> tuple[list[dict[str, Any]], str | None, str | None]:
    last_error: str | None = None
    for spec in reports:
        try:
            payload = eastmoney_datacenter(
                spec["report_name"],
                filter=spec.get("filter", ""),
                sort_columns=spec.get("sort_columns", ""),
                sort_types=spec.get("sort_types", ""),
                page_size=page_size,
                extra=spec.get("extra"),
                referer=spec.get("referer", "https://data.eastmoney.com/"),
            )
            rows = extract_datacenter_rows(payload)
            if rows:
                return rows, spec["report_name"], None
            last_error = f"{spec['report_name']} returned 0 rows"
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)[:200]
    return [], None, last_error


def fetch_margin_trading(ts_code: str, *, days: int = 60, page_size: int = 60) -> dict[str, Any]:
    code = normalize_ts_code(ts_code)
    symbol = ts_code_to_symbol(code)
    rows: list[dict[str, Any]] = []
    source = "RPTA_WEB_RZRQ_GGMX"
    error: str | None = None
    try:
        params = {
            "type": "RPTA_WEB_RZRQ_GGMX",
            "sty": "ALL",
            "source": "WEB",
            "p": "1",
            "ps": str(page_size),
            "st": "DATE",
            "sr": "-1",
            "filter": f"(scode={symbol})",
        }
        url = "https://datacenter.eastmoney.com/api/data/get?" + urllib.parse.urlencode(params, safe="()=")
        payload = eastmoney_get_json(url)
        raw_rows = (payload.get("result") or {}).get("data") or payload.get("data") or []
        rows = [r for r in raw_rows if isinstance(r, dict)]
    except Exception as exc:  # noqa: BLE001
        source = None
        error = str(exc)[:200]
    items: list[dict[str, Any]] = []
    for r in rows:
        items.append(
            {
                "trade_date": _date_str(_pick(r, "DATE", "TRADE_DATE")),
                "rzye": _to_float(_pick(r, "RZYE", "FIN_BALANCE", "MARGIN_BALANCE")),
                "rqye": _to_float(_pick(r, "RQYE", "SECURITY_BALANCE")),
                "rzmre": _to_float(_pick(r, "RZMRE", "FIN_BUY_AMT")),
                "rqyl": _to_float(_pick(r, "RQYL", "SECU_LENDING_VOLUME")),
                "rzrqye": _to_float(_pick(r, "RZRQYE", "TOTAL_BALANCE")),
            }
        )
    latest = items[0] if items else None
    prev = items[1] if len(items) > 1 else None
    change_pct = None
    if latest and prev and latest.get("rzrqye") is not None and prev.get("rzrqye") not in (None, 0):
        change_pct = (latest["rzrqye"] - prev["rzrqye"]) / abs(prev["rzrqye"]) * 100
    return {
        "source": source,
        "items": items,
        "latest": latest,
        "latest_balance_change_pct": change_pct,
        "error": error if not items else None,
    }


def fetch_block_trades(ts_code: str, *, days: int = 365, page_size: int = 50) -> dict[str, Any]:
    code = normalize_ts_code(ts_code)
    symbol = ts_code_to_symbol(code)
    rows, source, error = _try_datacenter_reports(
        [
            {
                "report_name": "RPT_DATA_BLOCKTRADE",
                "filter": f'(SECURITY_CODE="{symbol}")',
                "sort_columns": "TRADE_DATE",
                "sort_types": "-1",
            }
        ],
        page_size=page_size,
    )
    cutoff = (datetime.now() - timedelta(days=max(days, 1))).strftime("%Y-%m-%d")
    items: list[dict[str, Any]] = []
    for r in rows:
        trade_date = _date_str(_pick(r, "TRADE_DATE"))
        if trade_date and trade_date < cutoff:
            continue
        items.append({
            "trade_date": _date_str(_pick(r, "TRADE_DATE")),
            "price": _to_float(_pick(r, "PRICE", "DEAL_PRICE")),
            "close": _to_float(_pick(r, "CLOSE_PRICE")),
            "premium_discount_pct": _to_float(_pick(r, "PREMIUM_RATIO", "DISCOUNT_RATE")),
            "volume": _to_float(_pick(r, "DEAL_VOLUME", "VOLUME")),
            "amount": _to_float(_pick(r, "DEAL_AMT", "DEAL_AMOUNT", "AMOUNT")),
            "buyer": _pick(r, "BUYER_NAME", "BUYER", "BUYER_DEPT"),
            "seller": _pick(r, "SELLER_NAME", "SELLER", "SELLER_DEPT"),
        })
    discount_count = sum(1 for item in items if (item.get("premium_discount_pct") or 0) < 0)
    return {
        "source": source,
        "items": items,
        "summary": {
            "count": len(items),
            "amount_total": sum((item.get("amount") or 0) for item in items),
            "discount_count": discount_count,
        },
        "error": error if not items else None,
    }


def fetch_holder_num(ts_code: str, *, page_size: int = 20) -> dict[str, Any]:
    code = normalize_ts_code(ts_code)
    symbol = ts_code_to_symbol(code)
    rows, source, error = _try_datacenter_reports(
        [
            {
                "report_name": "RPT_HOLDERNUMLATEST",
                "filter": f'(SECURITY_CODE="{symbol}")',
                "sort_columns": "END_DATE",
                "sort_types": "-1",
            }
        ],
        page_size=page_size,
    )
    items = [
        {
            "end_date": _date_str(_pick(r, "END_DATE")),
            "holder_num": _to_int(_pick(r, "HOLDER_NUM", "TOTAL_NUM")),
            "holder_num_change_pct": _to_float(_pick(r, "HOLDER_NUM_RATIO", "HOLDER_NUM_CHANGE_RATIO")),
            "avg_market_cap": _to_float(_pick(r, "AVG_MARKET_CAP", "AVG_HOLD_MARKET_CAP")),
            "avg_hold_num": _to_float(_pick(r, "AVG_HOLD_NUM")),
        }
        for r in rows
    ]
    latest = items[0] if items else None
    return {"source": source, "items": items, "latest": latest, "error": error if not items else None}


def fetch_dividend_history(ts_code: str, *, page_size: int = 50) -> dict[str, Any]:
    code = normalize_ts_code(ts_code)
    symbol = ts_code_to_symbol(code)
    rows, source, error = _try_datacenter_reports(
        [
            {
                "report_name": "RPT_SHAREBONUS_DET",
                "filter": f'(SECURITY_CODE="{symbol}")',
                "sort_columns": "REPORT_DATE",
                "sort_types": "-1",
            }
        ],
        page_size=page_size,
    )
    items = [
        {
            "report_date": _date_str(_pick(r, "REPORT_DATE", "EQUITY_RECORD_DATE", "NOTICE_DATE")),
            "ex_dividend_date": _date_str(_pick(r, "EX_DIVIDEND_DATE", "EX_RIGHT_DATE")),
            "bonus_ratio": _to_float(_pick(r, "BONUS_RATIO")),
            "transfer_ratio": _to_float(_pick(r, "TRANSFER_RATIO")),
            "cash_dividend": _to_float(_pick(r, "CASH_DIVIDEND", "PRETAX_BONUS_RMB")),
            "plan": _pick(r, "IMPL_PLAN_PROFILE", "PLAN_EXPLAIN", "ASSIGN_PROGRESS"),
            "progress": _pick(r, "ASSIGN_PROGRESS", "PROGRESS"),
        }
        for r in rows
    ]
    cash_items = [item for item in items if item.get("cash_dividend") not in (None, 0)]
    return {
        "source": source,
        "items": items,
        "summary": {
            "count": len(items),
            "cash_dividend_count": len(cash_items),
            "latest_cash_dividend": cash_items[0].get("cash_dividend") if cash_items else None,
        },
        "error": error if not items else None,
    }


def fetch_unlock_warnings(ts_code: str, *, days: int = 365, page_size: int = 50) -> dict[str, Any]:
    code = normalize_ts_code(ts_code)
    symbol = ts_code_to_symbol(code)
    rows, source, error = _try_datacenter_reports(
        [
            {
                "report_name": "RPT_LIFT_STAGE",
                "filter": f'(SECURITY_CODE="{symbol}")',
                "sort_columns": "FREE_DATE",
                "sort_types": "-1",
            }
        ],
        page_size=page_size,
    )
    items = [
        {
            "free_date": _date_str(_pick(r, "FREE_DATE", "LIFT_DATE")),
            "holder_name": _pick(r, "HOLDER_NAME", "SHAREHOLDER_NAME"),
            "lift_type": _pick(r, "LIFT_TYPE", "FREE_TYPE"),
            "free_shares": _to_float(_pick(r, "FREE_SHARES", "LIFT_NUM", "FREE_NUM")),
            "free_market_cap": _to_float(_pick(r, "FREE_MARKET_CAP", "LIFT_MARKET_CAP")),
            "free_ratio": _to_float(_pick(r, "FREE_RATIO", "LIFT_RATIO")),
        }
        for r in rows
    ]
    today = _shanghai_today()
    upper_bound = today + timedelta(days=max(0, int(days)))
    upcoming = sorted(
        (
            (free_date, position, item)
            for position, item in enumerate(items)
            if (free_date := _valid_unlock_date(item.get("free_date"))) is not None
            and today <= free_date <= upper_bound
        ),
        key=lambda entry: (entry[0], entry[1]),
    )
    return {
        "source": source,
        "items": items,
        "summary": {
            "upcoming_count": len(upcoming),
            "upcoming_market_cap": sum((item.get("free_market_cap") or 0) for _, _, item in upcoming),
            "next_free_date": upcoming[0][2].get("free_date") if upcoming else None,
        },
        "error": error if not items else None,
    }


def build_capital_layer_signal(snapshot: dict[str, Any]) -> dict[str, Any]:
    signals: list[dict[str, Any]] = []
    margin = (snapshot.get("margin_trading") or {}).get("latest") or {}
    if margin.get("rzrqye") is not None:
        change_pct = (snapshot.get("margin_trading") or {}).get("latest_balance_change_pct")
        direction_cutoff = scoring.CAPITAL_LAYER_MARGIN_DIRECTION_CUTOFF
        direction = "rising" if (change_pct or 0) > direction_cutoff else "falling" if (change_pct or 0) < -direction_cutoff else "flat"
        signals.append({"type": "margin_balance", "direction": direction, "value": margin.get("rzrqye"), "change_pct": change_pct})
    blocks = (snapshot.get("block_trades") or {}).get("summary") or {}
    if blocks.get("count"):
        signals.append({"type": "block_trade", "count": blocks.get("count"), "amount_total": blocks.get("amount_total"), "discount_count": blocks.get("discount_count")})
    holders = (snapshot.get("holder_num") or {}).get("latest") or {}
    if holders.get("holder_num") is not None:
        signals.append({"type": "holder_num", "value": holders.get("holder_num"), "change_pct": holders.get("holder_num_change_pct")})
    unlock = (snapshot.get("unlock_warnings") or {}).get("summary") or {}
    if unlock.get("upcoming_count"):
        signals.append({"type": "unlock_pressure", "count": unlock.get("upcoming_count"), "next_free_date": unlock.get("next_free_date"), "market_cap": unlock.get("upcoming_market_cap")})
    dividend = (snapshot.get("dividend_history") or {}).get("summary") or {}
    if dividend.get("cash_dividend_count"):
        signals.append({"type": "dividend_history", "count": dividend.get("cash_dividend_count"), "latest_cash_dividend": dividend.get("latest_cash_dividend")})
    risk_count = sum(1 for s in signals if s["type"] in {"unlock_pressure", "block_trade"} and (s.get("count") or 0) > 0)
    confidence = scoring.CAPITAL_LAYER_CONFIDENCE_BASE + min(
        scoring.CAPITAL_LAYER_CONFIDENCE_CAP,
        len(signals) * scoring.CAPITAL_LAYER_CONFIDENCE_SIGNAL_STEP,
    )
    return {
        "signal_count": len(signals),
        "risk_count": risk_count,
        "confidence": round(confidence, 2),
        "signals": signals,
    }


def fetch_capital_layer_snapshot(ts_code: str) -> dict[str, Any]:
    code = normalize_ts_code(ts_code)
    snapshot = {
        "ts_code": code,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "margin_trading": fetch_margin_trading(code),
        "block_trades": fetch_block_trades(code),
        "holder_num": fetch_holder_num(code),
        "dividend_history": fetch_dividend_history(code),
        "unlock_warnings": fetch_unlock_warnings(code),
    }
    snapshot["structured_signal"] = build_capital_layer_signal(snapshot)
    return snapshot
