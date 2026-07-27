"""涨停板池服务 · Part C —— 合并 东财 push2ex(涨停梯队+封单额+首封) + THS(涨停原因题材);Redis 短 TTL。

盘中涨停池**实时变**(炸板/连板/封单收盘前变)→ **短 TTL(45s)、非日 TTL**;逐字段标 source(池=东财、题材=THS)。
诚实口径:fetched_at + as-of 快照说明(非终值);题材=平台标注非因果;封单单位元、价已 ÷1000。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from src.infrastructure.cache import get_or_set_json
from src.services.providers.eastmoney_zt_pool_service import fetch_zt_pool
from src.services.providers.ths_limit_up_reason_service import fetch_limit_up_reasons

_TTL_SECONDS = 45  # 短 TTL:盘中涨停池实时变,不能日 TTL
_TIERS = {"zt", "zb", "yesterday"}


def limit_up_pool(*, date_str: str | None = None, tier: str = "zt") -> dict[str, Any]:
    tier = tier if tier in _TIERS else "zt"
    resolved = (date_str or datetime.now().strftime("%Y%m%d")).replace("-", "")

    def _produce() -> dict[str, Any]:
        result = fetch_zt_pool(resolved, tier=tier)  # {items, tc, degraded}
        items = result["items"]
        degraded = bool(result.get("degraded"))
        reasons = {} if degraded else fetch_limit_up_reasons(resolved)  # degraded 时不配题材;源挂→{}(不阻断主池)
        for row in items:
            reason = reasons.get(row["ts_code"])
            if reason:
                row["reason_type"] = reason.get("reason_type")  # 题材(THS 标注、非因果)
                row["limit_up_type"] = reason.get("limit_up_type")
                row["suc_rate"] = reason.get("suc_rate")
                row["first_limit_up_time"] = reason.get("first_limit_up_time")
                row["reason_source"] = reason.get("source")  # 逐字段标 source
        return {
            "date": resolved,
            "tier": tier,
            # 命门:源异(源挂 / tc>0 但 pool 空)→ count=None、available=false,**禁显 count=0**(有 tc 却显 0=造假)。
            "count": None if degraded else len(items),
            "tc": result.get("tc"),  # 服务端声称条数(透明,让前端知"有 74 却没返")
            "items": items,
            "available": not degraded,
            "degraded": degraded,
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
            "as_of_note": (
                "源异·该档暂不可用(服务端有记录未返数据体、非无涨停)" if degraded
                else "盘中快照:炸板/连板/封单收盘前会变,非终值"
            ),
            "sources": {
                "pool": "eastmoney_push2ex",  # 涨停梯队 + 封单额(元) + 首封时间
                "reason": "ths_10jqka" if reasons else None,  # 题材原文(平台标注、非因果)
            },
            "reason_available": bool(reasons),
        }

    return get_or_set_json(f"limit_up_pool:{tier}:{resolved}", _produce, ttl_seconds=_TTL_SECONDS)
