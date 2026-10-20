"""同花顺热榜服务（dq.10jqka.com.cn）。

用途：
  - 抓取同花顺 fuyao 热榜（A 股 / 概念 / 行业），含 AI 题材归因 analyse 字段
  - 给盘前/盘后报告"今日强势股归因"提供 reason_tags 列表
  - StockPage / Dashboard 可加"今日热点 Top N"卡

接口形态（实测 2026-05-29 OK）：
  GET https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock
        ?stock_type=a&type=hour&list_type=normal
  Headers: Referer: https://q.10jqka.com.cn/

  返回 JSON：
    {
      "status_code": 0,
      "data": {
        "stock_list": [
          {
            "market": 17,           # 17=SH 33=SZ 22=ST
            "code": "600584",
            "name": "长电科技",
            "rate": "8079503.0",     # 同花顺热度值（人气分）
            "rise_and_fall": -3.54,  # 涨跌幅 (百分点；如 9.99 = +9.99%)
            "hot_rank_chg": 0,
            "order": 1,
            "tag": {
              "concept_tag": ["国家大基金持股", "先进封装"],
              "popularity_tag": "持续上榜",
              "live_tag": {...}     # 可能没有
            },
            "analyse": "1、...\n2、...",  # 可能没有
            "analyse_title": "炒作降温+概念澄清+资金流出"
          },
          ...
        ]
      }
    }

字段拆解 → 题材归因（reason_tags）：
  popularity_tag (热度标签，"5天3板")  ← 最高优先级
  concept_tag    (概念，至多 5 个)
  analyse_title  (AI 一句话归因，盘前/盘后报告直接用)
  rise_and_fall  (涨跌幅百分点，绝对值 ≥ 7.0 标 STRONG)
"""
from __future__ import annotations

import gzip
import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from src.config.live_cache_config import THS_HOT_RAW_CACHE_TTL_SECONDS
from src.infrastructure.cache import cache_key, get_json as cache_get_json
from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.infrastructure.postgres import fetch_all
from src.infrastructure.shared_live_cache import load_live_success
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.shared.ts_code import code_to_ts_code

logger = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

URL = "https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock"


HotType = Literal["hour", "day"]
"""hour=小时榜（实时刷新）；day=当日榜。"""

HotListType = Literal["normal", "concept", "industry"]
"""normal=股票热度；concept=概念热度；industry=行业热度。"""


@dataclass
class HotStock:
    order: int
    ts_code: str  # 600584.SH / 002185.SZ
    code: str
    name: str
    market_flag: int  # 17/33/22 等
    hot_score: float | None  # rate
    pct_chg: float | None  # rise_and_fall（小数）
    hot_rank_chg: int | None
    popularity_tag: str | None  # "5天3板" / "持续上榜"
    concept_tags: list[str] = field(default_factory=list)
    analyse_title: str | None = None  # "炒作降温+概念澄清+资金流出"
    analyse: str | None = None  # 多段 AI 归因正文
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_strong(self) -> bool:
        # pct_chg 是百分点（如 9.99 表示 +9.99%）
        return self.pct_chg is not None and abs(self.pct_chg) >= 7.0

    @property
    def reason_tags(self) -> list[str]:
        """合并热度标签 + 概念标签为一个 reason 列表。"""
        out: list[str] = []
        if self.popularity_tag:
            out.append(self.popularity_tag)
        out.extend(self.concept_tags[:5])
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "ts_code": self.ts_code,
            "code": self.code,
            "name": self.name,
            "market_flag": self.market_flag,
            "hot_score": self.hot_score,
            "pct_chg": self.pct_chg,
            "hot_rank_chg": self.hot_rank_chg,
            "popularity_tag": self.popularity_tag,
            "concept_tags": self.concept_tags,
            "analyse_title": self.analyse_title,
            "analyse": self.analyse,
            "is_strong": self.is_strong,
            "reason_tags": self.reason_tags,
            "raw": self.raw,
        }


# ---------------------------------------------------------------------------
# market_flag → ts_code 后缀
# ---------------------------------------------------------------------------


def _market_to_suffix(market: int, code: str) -> str:
    """同花顺 market 字段：17 = SH 主板/创业板（沪），33 = SZ 主板/创业板（深），
    22 = ST 板（沪深合并），其它走代码前缀启发式。

    首位 9 两段此前漏判落默认深市：920 北交所新主板段→BJ、900 沪 B→SH；
    约定对齐 eastmoney_zt_pool_service.code_to_ts_code（DT-SEATS 修法）。
    """
    if market == 17:
        return "SH"
    if market == 33:
        return "SZ"
    # ST 板或其它，按代码前缀判断
    inferred = code_to_ts_code(code)  # ST-2:启发式尾直接取 shared 后缀(原本即声明对齐)
    return inferred.rsplit(".", 1)[1] if "." in inferred else "SZ"


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


def _http_get(url: str, *, timeout: int = 8) -> bytes:
    response = get_shared_http_client().request(
        "GET",
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Encoding": "gzip",
            "Referer": "https://q.10jqka.com.cn/",
        },
        timeout=timeout,
    )
    raw = response.content
    if response.headers.get("Content-Encoding", "").lower() == "gzip" and raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    return raw


# ---------------------------------------------------------------------------
# 公共 API
# ---------------------------------------------------------------------------


def attach_industry(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """给热度榜项批量补 ``industry``:单查 stock_metadata、防 per-item N+1。

    无 ``ts_code`` 的项(概念/行业榜条目)原样返回、不强塞;查不到的 ts_code → industry=None(诚实缺)。
    """
    codes = sorted({str(it.get("ts_code")).upper() for it in items if it.get("ts_code")})
    if not codes:
        return items
    rows = fetch_all(
        "SELECT ts_code, industry FROM stock_metadata WHERE ts_code = ANY(:ts_codes)",
        {"ts_codes": codes},
    )
    industry_map = {str(row["ts_code"]).upper(): row.get("industry") for row in rows}
    return [
        {**it, "industry": industry_map.get(str(it.get("ts_code")).upper())} if it.get("ts_code") else it
        for it in items
    ]


def fetch_hot_stocks(
    *,
    hot_type: HotType = "hour",
    list_type: HotListType = "normal",
    limit: int = 50,
    prefer_cache: bool = False,
) -> list[dict[str, Any]]:
    """抓同花顺热榜（A 股股票级）。

    hot_type=hour 是实时榜（每分钟级别更新）；day 是当日榜。
    返回按热度排序的前 N 只（接口本身按 order 升序）。
    """
    if prefer_cache:
        cached = _cached_hot_stocks(hot_type=hot_type, list_type=list_type, limit=limit)
        if cached:
            return cached

    url = f"{URL}?stock_type=a&type={hot_type}&list_type={list_type}"
    try:
        loaded = load_live_success(
            _hot_live_cache_key(hot_type=hot_type, list_type=list_type),
            lambda: _fetch_hot_live_envelope(url),
            ttl_seconds=THS_HOT_RAW_CACHE_TTL_SECONDS,
            is_success=_hot_live_success,
        )
    except (HttpClientError, TimeoutError) as exc:
        cached = _cached_hot_stocks(hot_type=hot_type, list_type=list_type, limit=limit)
        if cached:
            for row in cached:
                row["source_quality"] = "cached_after_upstream_error"
                row["upstream_error"] = str(exc)[:200]
            return cached
        raise RuntimeError(f"ths_hot http fail: {exc}") from exc

    envelope = loaded.value if isinstance(loaded.value, dict) else {}
    payload = envelope.get("payload") if isinstance(envelope.get("payload"), dict) else {}

    if payload.get("status_code") != 0:
        cached = _cached_hot_stocks(hot_type=hot_type, list_type=list_type, limit=limit)
        if cached:
            for row in cached:
                row["source_quality"] = "cached_after_upstream_error"
                row["upstream_error"] = str(payload.get("status_msg"))[:200]
            return cached
        raise RuntimeError(f"ths_hot error: {payload.get('status_msg')}")

    rows = (payload.get("data") or {}).get("stock_list") or []
    out: list[HotStock] = []
    seen_codes: set[str] = set()  # A-2:上游偶发重复行 → 按 ts_code 保序去重(保留首次出现·实时路径兜底)
    for r in rows[:limit]:
        try:
            code = str(r.get("code") or "").strip()
            if not code:
                continue
            market = int(r.get("market") or 0)
            suffix = _market_to_suffix(market, code)
            ts_code = f"{code}.{suffix}"
            if ts_code in seen_codes:
                continue
            seen_codes.add(ts_code)
            tag = r.get("tag") or {}
            try:
                hot_score = float(r.get("rate")) if r.get("rate") is not None else None
            except (TypeError, ValueError):
                hot_score = None
            try:
                pct_chg = float(r.get("rise_and_fall")) if r.get("rise_and_fall") is not None else None
            except (TypeError, ValueError):
                pct_chg = None
            out.append(
                HotStock(
                    order=int(r.get("order") or 0),
                    ts_code=ts_code,
                    code=code,
                    name=str(r.get("name") or "").strip(),
                    market_flag=market,
                    hot_score=hot_score,
                    pct_chg=pct_chg,
                    hot_rank_chg=int(r.get("hot_rank_chg") or 0),
                    popularity_tag=(tag.get("popularity_tag") or "").strip() or None,
                    concept_tags=[c for c in (tag.get("concept_tag") or []) if c],
                    analyse_title=(r.get("analyse_title") or "").strip() or None,
                    analyse=r.get("analyse") or None,
                    raw=r,
                )
            )
        except Exception:  # noqa: BLE001 — 单行出错不影响整体
            logger.exception("parse ths hot row failed: %s", r)
            continue

    result = [item.to_dict() for item in out]
    if not loaded.hit:
        _persist_hot_stocks(result, hot_type=hot_type, list_type=list_type)
    for item in result:
        item.pop("raw", None)
    return result


def attribute_strong_stocks(
    rows: list[dict[str, Any]] | None = None,
    *,
    min_pct_chg: float = 7.0,
    top_n: int = 20,
) -> list[dict[str, Any]]:
    """从热榜里筛出今日强势股（默认涨幅 ≥ 7 个百分点），输出 reason_tags + analyse 给报告用。

    pct_chg 单位是百分点（来自接口 rise_and_fall）；如 +9.99 表示当日涨 9.99%。
    若 rows=None，则现拉一次热榜（默认 limit=100，覆盖更多强势股）。
    """
    if rows is None:
        rows = fetch_hot_stocks(hot_type="hour", limit=100)

    strong = [
        r for r in rows
        if r.get("pct_chg") is not None and r["pct_chg"] >= min_pct_chg
    ]
    strong.sort(key=lambda r: r.get("pct_chg") or 0, reverse=True)
    return strong[:top_n]


def hot_concepts_summary(rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """聚合热榜里的概念标签，按出现次数排序。"""
    if rows is None:
        rows = fetch_hot_stocks(hot_type="hour", limit=100)

    counter: dict[str, dict[str, Any]] = {}
    for r in rows:
        raw_pct = r.get("pct_chg")
        try:
            pct = float(raw_pct) if raw_pct is not None else None
        except (TypeError, ValueError):
            pct = None
        for tag in r.get("concept_tags") or []:
            ent = counter.setdefault(tag, {"concept": tag, "count": 0, "stocks": [], "_pct_sum": 0.0, "_pct_n": 0})
            ent["count"] += 1
            if pct is not None:  # ⑱ 累加全成员 pct(不止展示的 8 只)
                ent["_pct_sum"] += pct
                ent["_pct_n"] += 1
            if len(ent["stocks"]) < 8:
                ent["stocks"].append(
                    {
                        "ts_code": r.get("ts_code"),
                        "name": r.get("name"),
                        "pct_chg": r.get("pct_chg"),
                        "popularity_tag": r.get("popularity_tag"),
                    }
                )
    for ent in counter.values():
        # ⑱ 概念涨跌% = 成员 pct_chg 均值(全成员、内存已有、无新查);无成员 pct → None(诚实缺,不塞 0)
        ent["avg_pct_chg"] = round(ent["_pct_sum"] / ent["_pct_n"], 2) if ent["_pct_n"] else None
        del ent["_pct_sum"], ent["_pct_n"]
    items = sorted(counter.values(), key=lambda e: e["count"], reverse=True)
    return items[:30]


def fetched_at(*, hot_type: str = "hour", list_type: str = "normal") -> str:
    read = cache_get_json(_hot_live_cache_key(hot_type=hot_type, list_type=list_type))
    if read.hit and isinstance(read.value, dict) and read.value.get("source_quality") == "live":
        value = read.value.get("fetched_at")
        if value:
            return str(value)
    return datetime.now().isoformat(timespec="seconds")


def _hot_live_cache_key(*, hot_type: str, list_type: str) -> str:
    return cache_key("ths_hot_raw", hot_type, list_type)


def _fetch_hot_live_envelope(url: str) -> dict[str, Any]:
    raw = _http_get(url)
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ths_hot non-json: {exc}") from exc
    return {
        "payload": payload,
        "source_quality": "live",
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
    }


def _hot_live_success(value: Any) -> bool:
    payload = value.get("payload") if isinstance(value, dict) else None
    rows = ((payload.get("data") or {}).get("stock_list")) if isinstance(payload, dict) else None
    return (
        isinstance(value, dict)
        and value.get("source_quality") == "live"
        and isinstance(payload, dict)
        and payload.get("status_code") == 0
        and isinstance(rows, list)
        and bool(rows)
    )


def _cached_hot_stocks(*, hot_type: str, list_type: str, limit: int) -> list[dict[str, Any]]:
    try:
        rows = TimescaleHistoricalStore().list_ths_hot_stocks(hot_type=hot_type, list_type=list_type, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.debug("ths hot cache unavailable: %s", exc)
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        concept_tags = row.get("concept_tags") or []
        if not isinstance(concept_tags, list):
            concept_tags = []
        pct_chg = _to_float(row.get("pct_chg"))
        item = {
            "order": row.get("rank_order"),
            "ts_code": row.get("ts_code"),
            "code": row.get("code"),
            "name": row.get("name"),
            "market_flag": row.get("market_flag"),
            "hot_score": _to_float(row.get("hot_score")),
            "pct_chg": pct_chg,
            "hot_rank_chg": row.get("hot_rank_chg"),
            "popularity_tag": row.get("popularity_tag"),
            "concept_tags": concept_tags,
            "analyse_title": row.get("analyse_title"),
            "analyse": row.get("analyse"),
            "is_strong": pct_chg is not None and abs(pct_chg) >= 7.0,
            "reason_tags": ([row.get("popularity_tag")] if row.get("popularity_tag") else []) + concept_tags[:5],
            "cached": True,
            "source_quality": "timescale_cache",
            "snapshot_time": _iso(row.get("snapshot_time")),
            "trade_date": _iso_date(row.get("trade_date")),
        }
        out.append(item)
    return out


def _persist_hot_stocks(rows: list[dict[str, Any]], *, hot_type: str, list_type: str) -> int:
    if not rows:
        return 0
    snapshot_time = datetime.now()
    # PREMARKET-DATE-SEMANTICS ④(2026-07-16 红线):trade_date=最新已收盘交易日——
    # 原 snapshot_time.date() 把**抓取日**冒充行情日(盘前 07:30 抓 → 07-16 挂在 07-15
    # 收盘涨跌幅上=report 136「今日强势」根因之一);热榜涨跌幅恒为上一收盘值。
    # 日历读失败回退抓取日(修前口径·不臆造);snapshot_time 仍如实存抓取时刻。
    try:
        from src.services.data_sync.data_freshness import latest_closed_trade_date

        market_trade_date = latest_closed_trade_date(snapshot_time) or snapshot_time.date()
    except Exception:  # noqa: BLE001
        market_trade_date = snapshot_time.date()
    payload = []
    for row in rows:
        payload.append(
            {
                **row,
                "snapshot_time": snapshot_time,
                "trade_date": market_trade_date,
                "hot_type": hot_type,
                "list_type": list_type,
                "rank_order": row.get("order"),
                "provider": "ths",
                "raw": row.get("raw") or {},
            }
        )
    try:
        return TimescaleHistoricalStore().upsert_ths_hot_stocks(
            payload,
            ingest_batch_id=f"ths-hot-{hot_type}-{list_type}-{snapshot_time.isoformat(timespec='seconds')}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("persist ths hot failed: %s", exc)
        return 0


def _to_float(value: object) -> float | None:
    if value in (None, "", "-"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _iso(value: object) -> str | None:
    if hasattr(value, "isoformat"):
        return value.isoformat()  # type: ignore[no-any-return]
    return str(value) if value else None


def _iso_date(value: object) -> str | None:
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10] if value else None
