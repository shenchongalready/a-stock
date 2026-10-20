"""涨停原因/题材 · 同花顺 limit_up_pool(zero-auth)。Part C —— 补东财 push2ex 缺的**涨停原因题材**。

GET https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?page=1&limit=200&field=<ths_field_ids>&filter=HS,GEM2STAR&order_field=330324&order_type=0&date=YYYYMMDD
→ 每条: code + reason_type(题材如"人形机器人+5G") + limit_up_type(一字/换手/T字) + limit_up_suc_rate(封成率0-1) + first_limit_up_time(**unix 秒**)。
⚠️ THS field 内部 ID 与响应包裹层需真源确认(Codex/手验可选);源挂/结构外 → 空 dict(诚实降级,不阻断东财主池)。
题材=平台标注、**非因果**(不造"因 X 涨停"断言,只透原文)。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.services.providers.eastmoney_zt_pool_service import code_to_ts_code

logger = logging.getLogger(__name__)

_URL = (
    "https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool"
    "?page=1&limit=200&field=199112,10,9001,330323,330324,330325,9002,330329,133971,133970,3475914,9003,9004"
    "&filter=HS,GEM2STAR&order_field=330324&order_type=0&date={date}"
)
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
SOURCE = "ths_10jqka"


def _suc_rate(value: Any) -> float | None:
    try:
        return round(float(value), 4)
    except (TypeError, ValueError):
        return None


def _unix_to_hms(value: Any) -> str | None:
    """first_limit_up_time = unix **秒**(非毫秒) → HH:MM:SS;缺/坏 → None。"""
    try:
        ts = int(value)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    try:
        return datetime.fromtimestamp(ts).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return None


def fetch_limit_up_reasons(date_yyyymmdd: str) -> dict[str, dict[str, Any]]:
    """{ts_code: {reason_type, limit_up_type, suc_rate, first_limit_up_time, source}};源挂/结构外 → {}(诚实空)。"""
    try:
        payload = get_shared_http_client().get_json(
            _URL.format(date=date_yyyymmdd),
            headers={"User-Agent": _UA, "Referer": "https://data.10jqka.com.cn/"},
            timeout=10,
        )
    except (HttpClientError, ValueError) as exc:  # noqa: BLE001 - 诚实降级、不阻断东财主池
        logger.warning("ths limit-up reason fetch failed date=%s: %s", date_yyyymmdd, exc)
        return {}
    data = (payload or {}).get("data")
    rows = data.get("info") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        ts_code = code_to_ts_code(row.get("code"))
        if not ts_code:
            continue
        out[ts_code] = {
            "reason_type": row.get("reason_type"),  # 题材原文(平台标注、非因果)
            "limit_up_type": row.get("limit_up_type"),
            "suc_rate": _suc_rate(row.get("limit_up_suc_rate")),
            "first_limit_up_time": _unix_to_hms(row.get("first_limit_up_time")),
            "source": SOURCE,
        }
    return out
