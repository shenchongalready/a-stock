"""东方财富分钟级资金流服务（push2.eastmoney.com）。

用途：
  - 拉个股 1 分钟级主力 / 大单 / 中单 / 小单 / 超大单 净流入金额
  - 给 StockPage 加资金流分时图，给盘前/盘后报告作为持仓资金流向证据
  - 与 Tushare moneyflow 日级数据互补：push2 是分钟级实时（盘中刷新）

接口形态（实测 2026-05-29 OK）：
  GET https://push2.eastmoney.com/api/qt/stock/fflow/kline/get
        ?lmt=0&klt=1
        &secid={market}.{symbol}    # 1.SH / 0.SZ / 116.HK 等
        &fields1=f1,f2,f3,f7
        &fields2=f51,f52,f53,f54,f55,f56
  Headers: Referer: https://quote.eastmoney.com/

  返回 JSON：
    {
      "rc": 0,
      "data": {
        "code": "600000", "name": "浦发银行",
        "klines": [
          "2026-05-29 09:30,-7000000.0,12000000.0,-3000000.0,-15000000.0,8000000.0",
          ...
        ]
      }
    }

字段（kline 各列，单位：元）：
  f51: 时间戳 YYYY-MM-DD HH:MM
  f52: 主力净流入       (大单 + 超大单)
  f53: 小单净流入
  f54: 中单净流入
  f55: 大单净流入
  f56: 超大单净流入

资金流口径：
  - 主力 = 大单(20-100w) + 超大单(>100w)
  - 主力 + 中单 + 小单 ≈ 0（净流入总和归零）
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib import error

from src.services.providers.eastmoney_client_service import eastmoney_get_bytes, eastmoney_get_json, ts_code_to_secid
from src.utils.coercion import to_float_field as _to_float

logger = logging.getLogger(__name__)

URL = "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get"


KltType = Literal[1, 5, 15, 30, 60, 101]
"""1=1分钟; 5/15/30/60=多分钟; 101=日线（盘后会切换为日级）。"""


# ---------------------------------------------------------------------------
# ts_code → 东财 secid（market_flag.symbol）
# ---------------------------------------------------------------------------


def _http_get(url: str, *, timeout: int = 10, retries: int = 2) -> bytes:
    """带重试的 HTTP GET。东财 push2 偶发 RemoteDisconnected，需要 1-2 次重试。"""
    return eastmoney_get_bytes(url, referer="https://quote.eastmoney.com/", timeout=timeout, retries=retries)


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass
class FundFlowPoint:
    time: str  # "YYYY-MM-DD HH:MM"
    main_net: float | None  # 主力净流入（元）
    small_net: float | None  # 小单
    medium_net: float | None  # 中单
    big_net: float | None  # 大单（20-100w）
    super_big_net: float | None  # 超大单（>100w）

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.time,
            "main_net": self.main_net,
            "small_net": self.small_net,
            "medium_net": self.medium_net,
            "big_net": self.big_net,
            "super_big_net": self.super_big_net,
        }


@dataclass
class FundFlowResult:
    ts_code: str
    code: str | None
    name: str | None
    klt: int
    points: list[FundFlowPoint]
    fetched_at: str

    @property
    def latest(self) -> FundFlowPoint | None:
        return self.points[-1] if self.points else None

    @property
    def main_net_sum(self) -> float | None:
        """当日主力净流入累计（用 latest 点即可，因为接口本身已是累计值）。"""
        last = self.latest
        return last.main_net if last else None

    def to_dict(self) -> dict[str, Any]:
        last = self.latest
        return {
            "ts_code": self.ts_code,
            "code": self.code,
            "name": self.name,
            "klt": self.klt,
            "fetched_at": self.fetched_at,
            "points": [p.to_dict() for p in self.points],
            "latest": last.to_dict() if last else None,
            "main_net_sum": self.main_net_sum,
        }


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def _parse_kline(payload: dict[str, Any]) -> tuple[str | None, str | None, list[FundFlowPoint]]:
    if payload.get("rc") not in (0, None):
        raise RuntimeError(f"em_fund_flow rc={payload.get('rc')} msg={payload.get('rt')}")
    data = payload.get("data") or {}
    code = (data.get("code") or "").strip() or None
    name = (data.get("name") or "").strip() or None
    klines = data.get("klines") or []
    points: list[FundFlowPoint] = []
    for line in klines:
        parts = (line or "").split(",")
        if len(parts) < 6:
            continue
        time_str = parts[0].strip()
        points.append(
            FundFlowPoint(
                time=time_str,
                main_net=_to_float(parts[1]),
                small_net=_to_float(parts[2]),
                medium_net=_to_float(parts[3]),
                big_net=_to_float(parts[4]),
                super_big_net=_to_float(parts[5]),
            )
        )
    return code, name, points


# ---------------------------------------------------------------------------
# 公共 API
# ---------------------------------------------------------------------------


def fetch_fund_flow(
    ts_code: str,
    *,
    klt: KltType = 1,
    limit: int = 0,
) -> dict[str, Any]:
    """拉单只股票的资金流分时（默认 1 分钟级当日全部，limit=0 = 全量）。

    返回 dict：ts_code / code / name / klt / points[time, main_net, ...]
              / latest / main_net_sum / fetched_at
    """
    secid = ts_code_to_secid(ts_code)
    if not secid:
        raise ValueError(f"invalid ts_code: {ts_code}")

    url = (
        f"{URL}?lmt={limit}&klt={klt}&secid={secid}"
        "&fields1=f1,f2,f3,f7"
        "&fields2=f51,f52,f53,f54,f55,f56"
        "&ut=b2884a393a59ad64002292a3e90d46a5"
    )
    code: str | None = None
    name: str | None = None
    points: list[FundFlowPoint] = []
    error_msg: str | None = None
    try:
        payload = eastmoney_get_json(url, referer="https://quote.eastmoney.com/", timeout=10)
        code, name, points = _parse_kline(payload)
    except (error.HTTPError, error.URLError, TimeoutError, RuntimeError) as exc:
        # 上游不稳定时降级返回空 result + error 字段，避免阻塞 StockPage 渲染
        logger.warning("fund_flow %s soft-fail: %s", ts_code, exc)
        error_msg = str(exc)[:200]

    out = FundFlowResult(
        ts_code=ts_code.upper(),
        code=code,
        name=name,
        klt=int(klt),
        points=points,
        fetched_at=datetime.now().isoformat(timespec="seconds"),
    ).to_dict()
    if error_msg:
        out["error"] = error_msg
    return out


def fund_flow_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """聚合一组个股的当日资金流：净流入总和、净流入正/负个股数、Top 流入/流出。"""
    if not rows:
        return {"count": 0, "main_net_total": 0.0, "positive": 0, "negative": 0, "top_inflow": [], "top_outflow": []}

    sized = []
    for r in rows:
        latest = r.get("latest") or {}
        sized.append(
            {
                "ts_code": r.get("ts_code"),
                "name": r.get("name"),
                "main_net_sum": latest.get("main_net"),
            }
        )

    valid = [s for s in sized if s["main_net_sum"] is not None]
    pos = [s for s in valid if s["main_net_sum"] > 0]
    neg = [s for s in valid if s["main_net_sum"] < 0]
    pos_sorted = sorted(pos, key=lambda s: s["main_net_sum"] or 0, reverse=True)
    neg_sorted = sorted(neg, key=lambda s: s["main_net_sum"] or 0)
    top_inflow = pos_sorted[:10]
    top_outflow = neg_sorted[:10]

    total = sum(s["main_net_sum"] for s in valid)
    return {
        "count": len(valid),
        "main_net_total": total,
        "positive": len(pos),
        "negative": len(neg),
        "top_inflow": top_inflow,
        "top_outflow": top_outflow,
    }


def fetch_holdings_fund_flow(
    ts_codes: list[str],
    *,
    klt: KltType = 1,
) -> dict[str, Any]:
    """批量拉持仓的资金流（每只单独请求；单线程串行避免被风控）。

    输出包含逐只 details + 整体 summary。失败的单只不阻塞，记录在 errors 里。
    """
    details: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for code in ts_codes:
        try:
            details.append(fetch_fund_flow(code, klt=klt, limit=0))
        except Exception as exc:  # noqa: BLE001
            errors.append({"ts_code": code, "error": str(exc)[:200]})
    return {
        "details": details,
        "summary": fund_flow_summary(details),
        "errors": errors,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }
