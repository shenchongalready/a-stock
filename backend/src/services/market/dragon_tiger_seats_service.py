"""龙虎榜席位服务 · ⑲(存表 B) —— 读表→miss on-demand 拉+落表(历史随查随填);盘后 sync 全上榜股。

席位是收盘后发布、当日固定(非盘中变)→ 落表复用 + 游资追踪(跨股跨日)。源挂→诚实空/degraded、不造假。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_val
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.providers.eastmoney_dragon_tiger_seats_service import fetch_seats, fetch_seats_by_date
from src.utils.dates import flexible_date_value

_STORE = TimescaleHistoricalStore()


def _latest_billboard_date(ts_code: str) -> str | None:
    value = fetch_val(
        "SELECT MAX(trade_date) FROM ts_dragon_tiger_details WHERE ts_code = :ts_code",
        {"ts_code": ts_code.upper()},
    )
    parsed = flexible_date_value(value)
    return parsed.isoformat() if parsed else None


def _billboard_stocks_on(trade_date: str) -> list[str]:
    rows = fetch_all(
        "SELECT DISTINCT ts_code FROM ts_dragon_tiger_details WHERE trade_date = :trade_date",
        {"trade_date": trade_date},
    )
    return [str(r["ts_code"]) for r in rows if r.get("ts_code")]


def _fetch_and_store(ts_code: str, trade_date: str) -> list[dict[str, Any]]:
    fetched = fetch_seats(ts_code, trade_date)  # {buy:[], sell:[]}
    flat = [{**seat, "ts_code": ts_code, "trade_date": trade_date} for seat in fetched.get("buy", []) + fetched.get("sell", [])]
    if flat:
        _STORE.upsert_dragon_tiger_seats(flat)
    return flat


def dragon_tiger_seats(*, ts_code: str, trade_date: str | None = None) -> dict[str, Any]:
    """某股某日买/卖席位。读表→miss on-demand 拉+落表。trade_date 省略→该股最近上榜日。"""
    code = str(ts_code or "").strip().upper()
    if not code:
        return {"ts_code": None, "trade_date": None, "buy": [], "sell": [], "available": False}
    parsed = flexible_date_value(trade_date) if trade_date else None
    resolved = parsed.isoformat() if parsed else _latest_billboard_date(code)
    if not resolved:
        return {"ts_code": code, "trade_date": None, "buy": [], "sell": [], "available": False, "note": "该股无上榜记录"}

    rows = _STORE.list_seats_by_stock(ts_code=code, trade_date=resolved)
    if not rows:
        rows = _fetch_and_store(code, resolved) and _STORE.list_seats_by_stock(ts_code=code, trade_date=resolved)
        rows = rows or []
    buy = [r for r in rows if r.get("side") == "buy"]
    sell = [r for r in rows if r.get("side") == "sell"]
    return {
        "ts_code": code,
        "trade_date": resolved,
        "buy": buy,
        "sell": sell,
        "available": bool(buy or sell),
        "amount_unit": "yuan",  # 金额单位=元(诚实标注、前端如需万元自换)
        "as_of_note": "龙虎榜收盘后发布、当日固定(非盘中变)",
        "source": "eastmoney_billboard_detail",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }


def sync_dragon_tiger_seats(trade_date: str) -> dict[str, Any]:
    """盘后:某日全上榜股席位落表。**一次 by_date 拉全**(2-4 调、非每股 2 调);源挂/无席位的股进 degraded。"""
    parsed = flexible_date_value(trade_date)
    resolved = parsed.isoformat() if parsed else str(trade_date)
    stocks = _billboard_stocks_on(resolved)
    by_date = fetch_seats_by_date(resolved)  # {ts_code: {buy:[], sell:[]}} 一次(分页)拉全
    all_flat: list[dict[str, Any]] = []
    covered6: set[str] = set()
    for ts_code, sides in by_date.items():
        flat = [{**seat, "ts_code": ts_code, "trade_date": resolved} for seat in sides.get("buy", []) + sides.get("sell", [])]
        if flat:
            all_flat.extend(flat)
            covered6.add(str(ts_code).split(".")[0])
    seats_upserted = _STORE.upsert_dragon_tiger_seats(all_flat) if all_flat else 0
    degraded = [code for code in stocks if str(code).split(".")[0] not in covered6]  # 上榜但无席位=degraded(诚实)
    return {
        "trade_date": resolved,
        "stocks": len(stocks),
        "seats_upserted": seats_upserted,
        "degraded_codes": degraded,
        "degraded": bool(degraded),
    }


def sync_latest_dragon_tiger_seats() -> dict[str, Any]:
    """盘后 job 入口:对 summary 最近上榜日拉全席位(going-forward、随 summary 推进)。"""
    latest = fetch_val("SELECT MAX(trade_date) FROM ts_dragon_tiger_details", {})
    parsed = flexible_date_value(latest)
    if not parsed:
        return {"skipped": True, "reason": "no dragon-tiger summary"}
    return sync_dragon_tiger_seats(parsed.isoformat())


def desk_appearances(*, seat_name: str, limit: int = 100) -> dict[str, Any]:
    """游资追踪:某席位跨股跨日上榜记录(读表)。"""
    name = str(seat_name or "").strip()
    if not name:
        return {"seat_name": None, "appearances": [], "count": 0}
    rows = _STORE.list_appearances_by_desk(seat_name=name, limit=limit)
    return {"seat_name": name, "appearances": rows, "count": len(rows), "source": "ts_dragon_tiger_seats"}
