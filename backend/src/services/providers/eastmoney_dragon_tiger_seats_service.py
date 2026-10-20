"""龙虎榜席位 · 东财 RPT_BILLBOARD_DAILYDETAILSBUY/SELL(走 eastmoney_datacenter·带 Part B 节流)。⑲

filter=(TRADE_DATE='<YYYY-MM-DD>')(SECURITY_CODE="<6位>");字段 OPERATEDEPT_NAME(席位名)/BUY/SELL/NET(元)/
OPERATEDEPT_CODE("0"=机构专用席位)。返回 {buy:[TOP], sell:[TOP]}(各按买/卖额降序、seat_rank 1..N);源挂→诚实空。
金额单位=**元**(上层如需万元自换、诚实标注)。
"""
from __future__ import annotations

import logging
from typing import Any

from src.services.providers.eastmoney_client_service import eastmoney_datacenter, extract_datacenter_rows
from src.services.providers.eastmoney_zt_pool_service import code_to_ts_code

logger = logging.getLogger(__name__)

SOURCE = "eastmoney_billboard_detail"
_REPORTS = (
    ("buy", "RPT_BILLBOARD_DAILYDETAILSBUY", "BUY"),
    ("sell", "RPT_BILLBOARD_DAILYDETAILSSELL", "SELL"),
)
_SEAT_PAGE_SIZE = 500  # 每页拉够、减少节流翻页
_SEAT_MAX_PAGES = 20  # 安全上限(500×20=10000 席位/日/side·远超实际)


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _code6(ts_code: str) -> str:
    return str(ts_code or "").split(".")[0].strip()


_VALID_SUFFIXES = ("BJ", "SH", "SZ")


def _row_ts_code(row: dict[str, Any]) -> str:
    """东财 row → ts_code:优先用 SECUCODE 原后缀(若已带合法 .BJ/.SH/.SZ 直接用、不剥重推),
    无后缀/非法后缀 → 剥基码走 code_to_ts_code 规则兜底(北交所 920 / 沪 B 900 已修正)。"""
    raw = str(row.get("SECUCODE") or row.get("SECURITY_CODE") or "").strip().upper()
    if not raw:
        return ""
    base, dot, suffix = raw.partition(".")
    if dot and suffix in _VALID_SUFFIXES:
        return raw  # 东财原后缀权威、直接用
    return code_to_ts_code(base)  # 无后缀/非法后缀 → 规则兜底


def _parse_side(rows: list[dict[str, Any]], side: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for rank, row in enumerate(rows, start=1):
        out.append(
            {
                "side": side,
                "seat_rank": rank,
                "seat_name": row.get("OPERATEDEPT_NAME"),
                "buy_amt": _to_float(row.get("BUY")),  # 元
                "sell_amt": _to_float(row.get("SELL")),
                "net": _to_float(row.get("NET")),
                "is_institution": str(row.get("OPERATEDEPT_CODE") or "") == "0",  # "0"=机构专用席位
                "source": SOURCE,
            }
        )
    return out


def fetch_seats(ts_code: str, trade_date: str) -> dict[str, list[dict[str, Any]]]:
    """取某股某日买/卖席位。源挂/无数据 → 对应 side 空 list(诚实、不造假)。"""
    code = _code6(ts_code)
    date_str = str(trade_date or "").strip()
    if not code or not date_str:
        return {"buy": [], "sell": []}
    filter_str = f"(TRADE_DATE='{date_str}')(SECURITY_CODE=\"{code}\")"
    result: dict[str, list[dict[str, Any]]] = {}
    for side, report, sort_col in _REPORTS:
        try:
            payload = eastmoney_datacenter(
                report,
                filter=filter_str,
                sort_columns=sort_col,
                sort_types="-1",
                page_size=20,
                referer="https://data.eastmoney.com/",
            )
            result[side] = _parse_side(extract_datacenter_rows(payload), side)
        except Exception as exc:  # noqa: BLE001 - 源挂诚实空、不激进轮询
            logger.warning("dragon-tiger seats fetch failed side=%s %s@%s: %s", side, code, date_str, exc)
            result[side] = []
    return result


def _fetch_all_seat_rows(report: str, filter_str: str, sort_col: str) -> list[dict[str, Any]]:
    """真分页拉某 side 全行(用 result.pages 精确停、无则短页停)。每页走 eastmoney_datacenter(带 Part B 节流)。"""
    all_rows: list[dict[str, Any]] = []
    for page in range(1, _SEAT_MAX_PAGES + 1):
        payload = eastmoney_datacenter(
            report,
            filter=filter_str,
            sort_columns=sort_col,
            sort_types="-1",
            page_size=_SEAT_PAGE_SIZE,
            page_number=page,
            referer="https://data.eastmoney.com/",
        )
        rows = extract_datacenter_rows(payload)
        all_rows.extend(rows)
        pages = (payload.get("result") or {}).get("pages") if isinstance(payload, dict) else None
        if pages is not None:
            if page >= int(pages):
                break
        elif len(rows) < _SEAT_PAGE_SIZE:
            break
    return all_rows


def fetch_seats_by_date(trade_date: str) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """取某日**全上榜股**买/卖席位,一次(分页)拉 → {ts_code: {buy:[], sell:[]}}。

    filter 仅 (TRADE_DATE=..)、不带 SECURITY_CODE → 一天 2 side ×~1-2 页 = **~2-4 调**(非每股 2 调、消 N×2)。
    按 SECURITY_CODE 分组、per-code 内 seat_rank 1..N(全局按额降序、分组保序);源挂→对应 side 略过(诚实、不造假)。
    """
    date_str = str(trade_date or "").strip()
    if not date_str:
        return {}
    filter_str = f"(TRADE_DATE='{date_str}')"
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for side, report, sort_col in _REPORTS:
        try:
            rows = _fetch_all_seat_rows(report, filter_str, sort_col)
        except Exception as exc:  # noqa: BLE001 - 源挂诚实略过该 side
            logger.warning("dragon-tiger seats by_date fetch failed side=%s @%s: %s", side, date_str, exc)
            continue
        by_code: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            ts_code = _row_ts_code(row)
            if ts_code:
                by_code.setdefault(ts_code, []).append(row)
        for ts_code, code_rows in by_code.items():
            out.setdefault(ts_code, {"buy": [], "sell": []})[side] = _parse_side(code_rows, side)
    return out
