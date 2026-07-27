"""涨停板池 · 东财 push2ex(涨停/炸板/昨日涨停)。Part C —— 走 eastmoney_get_json(带节流)。

push2ex.eastmoney.com/{getTopicZTPool|getTopicZBPool|getYesterdayZTPool}
  ?ut=<token>&dpt=wz.ztzt&Pageindex=0&pagesize=10000&sort=<...>&date=YYYYMMDD
→ data.pool[]: c(码) n(名) p(价×1000) ztp(涨停价×1000) zdp(涨跌%) lbc(连板) fbt/lbt(封时 HHMMSS)
  fund(封单额·元) zbc(炸板次数) hs(换手%) hybk(行业) zttj({days,ct}) ltsz(流通市值)。
⚠️ 价字段东财整数×1000 存储、须 ÷1000;封单额单位=元(非万元);盘中数据收盘前会变(as-of 快照)。
"""
from __future__ import annotations

import logging
from typing import Any

from src.services.providers.eastmoney_client_service import eastmoney_get_json

logger = logging.getLogger(__name__)

_UT = "7eea3edcaed734bea9cbfc24409ed989"  # push2ex 公开常量 token
_BASE = "https://push2ex.eastmoney.com"
_ENDPOINTS = {
    "zt": ("getTopicZTPool", "fbt:asc"),        # 涨停池
    "zb": ("getTopicZBPool", "fbt:asc"),        # 炸板池(参考实证:ZB 同用 fbt:asc;fund:asc 会致 tc>0 但 pool=[])
    "yesterday": ("getYesterdayZTPool", "zs:desc"),  # 昨日涨停(今日表现)
}
SOURCE = "eastmoney_push2ex"


# ST-2 案 B(2026-07-10):事实标准上移 src/services/shared/ts_code——此处 re-export 保既有
# import 面(ir_record/ths_limit_up_reason/dragon_tiger_seats 均 from 此模块 import)
from src.services.shared.ts_code import code_to_ts_code  # noqa: F401


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _div1000(value: Any) -> float | None:
    v = _to_float(value)
    return round(v / 1000, 3) if v is not None else None


def _round2(value: Any) -> float | None:
    v = _to_float(value)
    return round(v, 2) if v is not None else None


def _fmt_hms(value: Any) -> str | None:
    """HHMMSS(int) → HH:MM:SS;缺/坏 → None。"""
    try:
        s = f"{int(value):06d}"
    except (TypeError, ValueError):
        return None
    return f"{s[0:2]}:{s[2:4]}:{s[4:6]}"


def fetch_zt_pool(date_yyyymmdd: str, *, tier: str = "zt") -> dict[str, Any]:
    """取某日涨停/炸板/昨日涨停池 → {items, tc, degraded}。

    tc = 服务端声称总条数。**degraded 命门**:源挂,或 tc>0 但 pool=[](服务端知有记录却没返数据体)→ degraded=True,
    上层禁显 count=0(有 tc 却显 0 = DE-FAB 造假)。tc=0 且空 = 该日无记录(合法、非 degraded)。
    """
    endpoint, sort = _ENDPOINTS.get(tier, _ENDPOINTS["zt"])
    url = f"{_BASE}/{endpoint}?ut={_UT}&dpt=wz.ztzt&Pageindex=0&pagesize=10000&sort={sort}&date={date_yyyymmdd}"
    try:
        payload = eastmoney_get_json(url, referer="https://quote.eastmoney.com/")
    except Exception as exc:  # noqa: BLE001 - 源挂诚实降级、不激进轮询
        logger.warning("zt pool fetch failed tier=%s date=%s: %s", tier, date_yyyymmdd, exc)
        return {"items": [], "tc": None, "degraded": True}
    data = (payload or {}).get("data") or {}
    pool = data.get("pool") or []
    tc = data.get("tc")
    items: list[dict[str, Any]] = []
    for p in pool:
        zttj = p.get("zttj") or {}
        items.append(
            {
                "ts_code": code_to_ts_code(p.get("c")),
                "name": p.get("n"),
                "price": _div1000(p.get("p")),  # ÷1000
                "limit_up_price": _div1000(p.get("ztp")),
                "pct": _round2(p.get("zdp")),
                "limit_days": p.get("lbc"),  # 连板数
                "first_seal": _fmt_hms(p.get("fbt")),  # 首封时间
                "last_seal": _fmt_hms(p.get("lbt")),
                "seal_fund": _to_float(p.get("fund")),  # 封单额(元)
                "break_times": p.get("zbc"),  # 炸板次数
                "turnover": _round2(p.get("hs")),  # 换手%
                "industry": p.get("hybk"),
                "zt_stat": f'{zttj.get("days", "?")}天{zttj.get("ct", "?")}板' if zttj else None,
                "float_mv": _to_float(p.get("ltsz")),  # 流通市值
                "source": SOURCE,
            }
        )
    # tc>0 但 pool=[] → 源异(炸板池现症):禁显 count=0、标 degraded。
    degraded = not items and isinstance(tc, (int, float)) and tc > 0
    return {"items": items, "tc": tc, "degraded": bool(degraded)}


def archive_zt_pool(date_yyyymmdd: str | None = None) -> dict[str, Any]:
    """盘后归档三池 → ts_zt_pool(裁定包 2026-07-09·迁移 092)。

    幂等:(trade_date, tier, ts_code) ON CONFLICT DO UPDATE(重跑覆盖当日);
    degraded 池诚实跳过(不写假空日·log 留痕);走既有东财节流入口(fetch_zt_pool 内)。
    """
    from datetime import date as _date

    from src.infrastructure.postgres import execute

    day = str(date_yyyymmdd or _date.today().strftime("%Y%m%d"))
    trade_date = f"{day[:4]}-{day[4:6]}-{day[6:8]}"
    stats: dict[str, Any] = {"trade_date": trade_date, "tiers": {}, "degraded_tiers": []}
    for tier in _ENDPOINTS:
        result = fetch_zt_pool(day, tier=tier)
        if result.get("degraded"):
            stats["degraded_tiers"].append(tier)  # 源异:不落行(假空日比缺日更毒)
            logger.warning("zt pool archive degraded tier=%s date=%s tc=%s", tier, day, result.get("tc"))
            continue
        rows = 0
        for item in result.get("items") or []:
            if not item.get("ts_code"):
                continue
            execute(
                # tenant-ok: 全局行情归档表(非 user-scoped)。
                """
                INSERT INTO ts_zt_pool (
                    trade_date, tier, ts_code, name, price, limit_up_price, pct, limit_days,
                    first_seal, last_seal, seal_fund, break_times, turnover, industry,
                    zt_stat, float_mv, source, archived_at
                )
                VALUES (
                    :trade_date, :tier, :ts_code, :name, :price, :limit_up_price, :pct, :limit_days,
                    :first_seal, :last_seal, :seal_fund, :break_times, :turnover, :industry,
                    :zt_stat, :float_mv, :source, now()
                )
                ON CONFLICT (trade_date, tier, ts_code) DO UPDATE SET
                    price = EXCLUDED.price, limit_up_price = EXCLUDED.limit_up_price,
                    pct = EXCLUDED.pct, limit_days = EXCLUDED.limit_days,
                    first_seal = EXCLUDED.first_seal, last_seal = EXCLUDED.last_seal,
                    seal_fund = EXCLUDED.seal_fund, break_times = EXCLUDED.break_times,
                    turnover = EXCLUDED.turnover, industry = EXCLUDED.industry,
                    zt_stat = EXCLUDED.zt_stat, float_mv = EXCLUDED.float_mv,
                    archived_at = now()
                """,
                {
                    "trade_date": trade_date,
                    "tier": tier,
                    "ts_code": item.get("ts_code"),
                    "name": item.get("name"),
                    "price": item.get("price"),
                    "limit_up_price": item.get("limit_up_price"),
                    "pct": item.get("pct"),
                    "limit_days": item.get("limit_days"),
                    "first_seal": item.get("first_seal"),
                    "last_seal": item.get("last_seal"),
                    "seal_fund": item.get("seal_fund"),
                    "break_times": item.get("break_times"),
                    "turnover": item.get("turnover"),
                    "industry": item.get("industry"),
                    "zt_stat": item.get("zt_stat"),
                    "float_mv": item.get("float_mv"),
                    "source": item.get("source"),
                },
            )
            rows += 1
        stats["tiers"][tier] = rows
    return stats
