"""指数日线 · 腾讯 fqkline(不封 IP、与已集成 realtime qt.gtimg.cn 同源族)。⑳

GET https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=<qt>,day,<start>,<end>,<count>,qfq
返回 {"data": {<qt>: {"day": [["2026-06-30", open, close, high, low, volume], ...]}}}
  ⚠️ day 数组字段序 = [日期, open, **close(第3位·index 2)**, high, low, volume];**指数无 amount/无复权**。
单请求大 count 少打(回测一次拉全区间);源挂/深度外 → **诚实空**(不造假、不激进轮询)。
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.services.providers.tencent_quote_service import _ts_code_to_qt

logger = logging.getLogger(__name__)

_FQKLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
SOURCE = "tencent_fqkline"


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fetch_index_daily(
    ts_code: str,
    *,
    start: date | str | None = None,
    end: date | str | None = None,
    count: int = 2000,
) -> list[dict[str, Any]]:
    # ⚠️ count 上限:腾讯 fqkline 请求 ≥3000 根**空返**;2000 实证可用且覆盖 2018+ 足够 benchmark 回测。
    """取指数近 count 根(或 [start,end])日线,升序 [{ts_code,trade_date,open,high,low,close,volume,source}]。

    源挂 / 无数据 / 不可映射码 → **空 list**(诚实、不造假,由上层落诚实空态)。
    """
    qt = _ts_code_to_qt(ts_code)
    if not qt:
        logger.warning("index kline: unmappable ts_code %s", ts_code)
        return []
    start_s = start.isoformat() if isinstance(start, date) else (start or "")
    end_s = end.isoformat() if isinstance(end, date) else (end or "")
    param = f"{qt},day,{start_s},{end_s},{int(count)},qfq"
    try:
        payload = get_shared_http_client().get_json(f"{_FQKLINE_URL}?param={param}", timeout=15)
    except (HttpClientError, ValueError) as exc:  # noqa: BLE001 - 源挂诚实空、不激进轮询
        logger.warning("index kline fetch failed for %s: %s", ts_code, exc)
        return []
    node = ((payload or {}).get("data") or {}).get(qt) or {}
    day = node.get("qfqday") or node.get("day") or []  # qfq 命中 qfqday;指数无复权时退 day
    code = ts_code.upper()
    rows: list[dict[str, Any]] = []
    for item in day:
        if not item or len(item) < 6:
            continue
        # [日期, open, close, high, low, volume] —— close 在第 3 位(index 2),别取错
        rows.append(
            {
                "ts_code": code,
                "trade_date": str(item[0]),
                "open": _to_float(item[1]),
                "close": _to_float(item[2]),
                "high": _to_float(item[3]),
                "low": _to_float(item[4]),
                "volume": _to_float(item[5]),
                "source": SOURCE,
            }
        )
    return rows
