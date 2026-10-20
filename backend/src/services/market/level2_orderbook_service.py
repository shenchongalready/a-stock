"""五档盘口服务（基于腾讯 qt.gtimg.cn）。

原计划用 mootdx 通达信 L2，但 mootdx 依赖庞大且未安装。这里改用
腾讯实时行情同源 API：v_sh600000=... 的字段里已经包含买一~买五 / 卖一~卖五
的价格 + 数量（这部分对所有用户开放，不需要 L2 权限）。

返回结构：
  - ts_code, name, time
  - bids: [(price, volume), ...] 长度 5
  - asks: [(price, volume), ...] 长度 5
  - latest_price, pre_close, ask_total, bid_total
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from src.services.shared.ts_code import code_to_ts_code
from src.infrastructure.http_client import get_shared_http_client
from src.utils.coercion import to_float_loose_dash as _to_float

logger = logging.getLogger(__name__)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Level2/1.0"


def _to_qt_code(ts_code: str) -> str:
    # ST-2 案 B:推断段走 shared(修盲 9→SH);qt 前缀映射壳保留·未知形状兜底 sh 与旧同
    code = code_to_ts_code(ts_code.strip().upper())
    if code.endswith(".SZ"):
        return f"sz{code[:6]}"
    if code.endswith(".BJ"):
        return f"bj{code[:6]}"
    return f"sh{code[:6]}"


def _fetch_qt_line(qt_code: str) -> str:
    url = f"https://qt.gtimg.cn/q={qt_code}"
    return get_shared_http_client().get_text(
        url,
        headers={
            "User-Agent": UA,
            "Referer": "https://stockapp.finance.qq.com/",
        },
        timeout=8,
        encoding="gbk",
        errors="replace",
    )


def fetch_orderbook(ts_code: str) -> dict[str, Any]:
    """五档盘口。"""
    code = ts_code.strip().upper()
    qt_code = _to_qt_code(code)
    text = _fetch_qt_line(qt_code)
    if "=" not in text or '"' not in text:
        return {"ts_code": code, "error": "empty quote", "fetched_at": datetime.now().isoformat(timespec="seconds")}
    body = text.split('"', 2)[1]
    fields = body.split("~")
    # qt 字段结构：1=name 2=code 3=price 4=pre_close 5=open ... 9=volume 10=outVol
    # 买盘 5 档：9（买一价 vol） 10（买二）...；详见腾讯字段表
    # 实测索引：
    #   3=price 4=preClose 5=open 6=volume(?）...
    #   9=买一价 10=买一量 11=买二价 12=买二量 ... 17=买五价 18=买五量
    #   19=卖一价 20=卖一量 ... 27=卖五价 28=卖五量
    bids: list[dict[str, float | None]] = []
    asks: list[dict[str, float | None]] = []
    try:
        for i in range(5):
            bid_p = _to_float(fields[9 + i * 2])
            bid_v = _to_float(fields[10 + i * 2])
            bids.append({"price": bid_p, "volume": bid_v})
        for i in range(5):
            ask_p = _to_float(fields[19 + i * 2])
            ask_v = _to_float(fields[20 + i * 2])
            asks.append({"price": ask_p, "volume": ask_v})
    except Exception as exc:  # noqa: BLE001
        logger.warning("orderbook parse failed for %s: %s", code, exc)

    return {
        "ts_code": code,
        "name": fields[1] if len(fields) > 1 else None,
        "latest_price": _to_float(fields[3]) if len(fields) > 3 else None,
        "pre_close": _to_float(fields[4]) if len(fields) > 4 else None,
        "time": fields[30] if len(fields) > 30 else None,
        "bids": bids,
        "asks": asks,
        "bid_total_volume": sum((b.get("volume") or 0) for b in bids),
        "ask_total_volume": sum((a.get("volume") or 0) for a in asks),
        "source": "qt.gtimg.cn (Level-1 五档)",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }
