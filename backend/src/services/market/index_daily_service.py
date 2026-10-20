"""指数日线服务 · ⑳ —— config(INDEX_DAILY_CODES/is_index_code) + sync 保鲜 + list 包装。

benchmark 回测(_benchmark_curve)与今日页 spark(list_daily_quotes)读 ``ts_index_daily``(**纯查表·无 gap-fill**);
盘后调度 refresh_index_daily_today 取当日 bar upsert 保鲜。源=腾讯 fqkline(不封);跨源 close 由 store 落 source 标注。
源挂/无数据 → 诚实空/degraded(不造假、不激进轮询)。
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

from src.config.runtime_env import runtime_env_str
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.providers.tencent_index_kline_service import fetch_index_daily

logger = logging.getLogger(__name__)

_STORE = TimescaleHistoricalStore()

# 默认 8 只 benchmark 指数(.env INDEX_DAILY_CODES 逗号分隔覆盖)。
_DEFAULT_INDEX_DAILY_CODES = (
    "000001.SH", "399001.SZ", "399006.SZ", "000688.SH",
    "000300.SH", "000905.SH", "000906.SH", "000852.SH",
)


def _load_index_daily_codes() -> frozenset[str]:
    raw = runtime_env_str("INDEX_DAILY_CODES", "")  # ST-5 settings 收口(解析口径不变)
    codes = tuple(c.strip().upper() for c in raw.split(",") if c.strip())
    return frozenset(codes or _DEFAULT_INDEX_DAILY_CODES)


INDEX_DAILY_CODES = _load_index_daily_codes()


def is_index_code(code: Any) -> bool:
    """是否 benchmark 指数码 → 读路径据此分流到 ts_index_daily(个股仍 ts_daily_quotes)。"""
    return str(code or "").strip().upper() in INDEX_DAILY_CODES


def sync_index_daily(
    codes: list[str] | None = None,
    *,
    start: date | str | None = None,
    end: date | str | None = None,
    count: int = 2000,  # 腾讯 fqkline ≥3000 空返;2000 实证可用、覆盖 2018+(首回填/全量拉都用它)
) -> dict[str, Any]:
    """拉指数日线(腾讯 fqkline)并 upsert(last-wins 保鲜)。

    返回 {synced_codes, rows_upserted, degraded_codes, degraded}。源挂/无数据的码进 degraded_codes(诚实标、不造假)。
    """
    target = [str(c).strip().upper() for c in (codes if codes is not None else INDEX_DAILY_CODES) if str(c).strip()]
    rows_upserted = 0
    degraded: list[str] = []
    for code in target:
        rows = fetch_index_daily(code, start=start, end=end, count=count)
        if not rows:
            degraded.append(code)
            continue
        rows_upserted += _STORE.upsert_index_daily(rows)
    if degraded:
        logger.warning("index daily sync degraded for %s", degraded)
    return {
        "synced_codes": len(target) - len(degraded),
        "rows_upserted": rows_upserted,
        "degraded_codes": degraded,
        "degraded": bool(degraded),
    }


def refresh_index_daily_today(*, days_back: int = 5) -> dict[str, Any]:
    """盘后保鲜:取近端(count≈days_back+缓冲)当日 bar upsert(last-wins 覆盖当日/近端)。"""
    return sync_index_daily(count=max(int(days_back), 2) + 3)


def list_index_daily(ts_code: str, limit: int = 30) -> list[dict[str, Any]]:
    return _STORE.list_index_daily(ts_code=ts_code, limit=limit)
