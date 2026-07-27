"""一致预期 EPS / 利润预测服务（来自东财数据中心）。

数据源
======
- 端点：https://datacenter-web.eastmoney.com/api/data/v1/get
- reportName=RPT_RES_PROFITPREDICT
- filter=(SECUCODE="600519.SH")
- 返回每年（PREDICT_YEAR）一致预期：EPS / PE / 归母净利 / 营业收入

注：名称仍叫 ths_eps_forecast 是为了保持本期 P1 的需求清单一致；
   但实际接入的是东财端点（同花顺一致预期需要登录态、且接口频繁变更）。
   日后若 X-Claw key 到位可以再切换到同花顺真实接口。

返回字段对齐：
  - predict_year (int)
  - eps (float)
  - pe (float)
  - net_profit (float, 元)
  - revenue (float, 元)
  - growth_yoy (float|None)：基于上一年 net_profit 算
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import Any

from src.services.providers.eastmoney_client_service import eastmoney_datacenter, extract_datacenter_rows
from src.utils.coercion import to_float_loose as _to_float

logger = logging.getLogger(__name__)


@dataclass
class EpsForecast:
    predict_year: int
    eps: float | None
    pe: float | None
    net_profit: float | None
    revenue: float | None
    growth_yoy: float | None  # 与上一年比较的同比 %


def fetch_eps_forecast(ts_code: str) -> dict[str, Any]:
    """拉取一致预期 EPS / 利润预测（最近 5 年含未来）。

    输入：ts_code 形如 600519.SH / 000001.SZ。
    输出：{
      ts_code, source: 'eastmoney',
      forecasts: [EpsForecast, ...] 按 predict_year 升序,
      latest_year, latest_eps, latest_pe,
      avg_growth_pct: 未来 N 年净利复合增速 %（CAGR）,
      fetched_at,
    }
    """
    code = ts_code.strip().upper()
    if "." not in code:
        raise ValueError(f"ts_code 必须形如 600000.SH，收到 {ts_code}")
    filter_str = f'(SECUCODE="{code}")'
    payload = eastmoney_datacenter(
        "RPT_RES_PROFITPREDICT",
        filter=filter_str,
        sort_columns="PREDICT_YEAR",
        sort_types="1",
        page_size=10,
    )

    rows = extract_datacenter_rows(payload)
    forecasts: list[EpsForecast] = []
    prev_np: float | None = None
    for r in rows:
        np = _to_float(r.get("PARENT_NETPROFIT"))
        growth = None
        if np is not None and prev_np not in (None, 0):
            growth = (np - prev_np) / abs(prev_np) * 100  # type: ignore[operator]
        forecasts.append(
            EpsForecast(
                predict_year=int(r.get("PREDICT_YEAR") or 0),
                eps=_to_float(r.get("EPS")),
                pe=_to_float(r.get("PE")),
                net_profit=np,
                revenue=_to_float(r.get("TOTAL_OPERATE_INCOME")),
                growth_yoy=growth,
            )
        )
        if np is not None:
            prev_np = np

    forecasts.sort(key=lambda f: f.predict_year)

    latest = forecasts[-1] if forecasts else None
    cagr_pct: float | None = None
    if len(forecasts) >= 2:
        first_np = forecasts[0].net_profit
        last_np = forecasts[-1].net_profit
        years = forecasts[-1].predict_year - forecasts[0].predict_year
        if first_np and last_np and first_np > 0 and last_np > 0 and years > 0:
            cagr_pct = ((last_np / first_np) ** (1 / years) - 1) * 100

    from datetime import datetime

    return {
        "ts_code": code,
        "source": "eastmoney_RPT_RES_PROFITPREDICT",
        "forecasts": [asdict(f) for f in forecasts],
        "latest_year": latest.predict_year if latest else None,
        "latest_eps": latest.eps if latest else None,
        "latest_pe": latest.pe if latest else None,
        "avg_growth_pct": cagr_pct,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }
