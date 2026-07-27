"""腾讯实时行情服务（qt.gtimg.cn）。

用途：
  - 给 StockPage / 盘前盘后报告 / 调度任务提供 *实时* 报价（精确到秒），
    替代 Tushare daily（T-1 收盘价 + 隔天才更新）。
  - 字段：name / price / pct_chg / chg / open / high / low / pre_close /
            volume / amount / pe_ttm / pb / total_mv / circ_mv / turnover /
            limit_up / limit_down / amplitude / quote_time / status

接口形态：
  GET https://qt.gtimg.cn/q=sh600000,sz000001,sz399001
  返回 GBK 编码的 JS 字符串：
    v_sh600000="1~浦发银行~600000~9.32~9.21~9.18~..."
    v_sz000001="51~平安银行~000001~..."
  字段是 ~ 分隔的固定位次，参考 akshare / sf-tools 的实测映射。

限频：
  - 单次请求支持最多 ~40 只股票（URL 长度限制）。
  - 不需要 token / Referer，但带常见浏览器 UA 更稳。
  - 实测 0.1-0.3s 内返回；本服务 0.05s 一次重试，最多 2 次。

字段位次（关键字段，行业惯例 + 实测核对，1-based 切片后转 0-based）：
   0: market_flag (1=沪 / 51=深 等)
   1: name
   2: symbol
   3: price          当前价
   4: pre_close      昨收
   5: open           今开
   6: volume_lots    成交量(手)
  30: quote_time     时间戳 YYYYMMDDHHMMSS
  31: chg            涨跌额
  32: pct_chg        涨跌幅 %
  33: high           最高
  34: low            最低
  36: volume_lots2   成交量(手) 重复
  37: amount_wan     成交额(万元)
  38: turnover_pct   换手率 %
  39: pe_ttm         PE(TTM)
  43: amplitude      振幅 %
  44: circ_mv_yi     流通市值(亿)
  45: total_mv_yi    总市值(亿)
  46: pb             PB
  47: limit_up       涨停价
  48: limit_down     跌停价
"""
from __future__ import annotations

import gzip
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from src.config.live_cache_config import REALTIME_QUOTE_CACHE_TTL_SECONDS
from src.infrastructure.cache import cache_key
from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.infrastructure.shared_live_cache import load_live_success
from src.utils.coercion import to_float_field as _to_float

logger = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

URL = "https://qt.gtimg.cn/q={query}"


@dataclass
class RealtimeQuote:
    ts_code: str
    name: str | None
    price: float | None
    pre_close: float | None
    open: float | None
    high: float | None
    low: float | None
    chg: float | None
    pct_chg: float | None  # %
    volume: float | None  # 股
    amount: float | None  # 元
    turnover: float | None  # %
    pe_ttm: float | None
    pb: float | None
    total_mv: float | None  # 元
    circ_mv: float | None  # 元
    limit_up: float | None
    limit_down: float | None
    amplitude: float | None  # %
    quote_time: datetime | None
    status: str  # OK / SUSPENDED / NOT_FOUND / ERROR

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts_code": self.ts_code,
            "name": self.name,
            "price": self.price,
            "pre_close": self.pre_close,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "chg": self.chg,
            "pct_chg": self.pct_chg,
            "volume": self.volume,
            "amount": self.amount,
            "turnover": self.turnover,
            "pe_ttm": self.pe_ttm,
            "pb": self.pb,
            "total_mv": self.total_mv,
            "circ_mv": self.circ_mv,
            "limit_up": self.limit_up,
            "limit_down": self.limit_down,
            "amplitude": self.amplitude,
            "quote_time": self.quote_time.isoformat() if self.quote_time else None,
            "status": self.status,
        }


# ---------------------------------------------------------------------------
# 编码辅助
# ---------------------------------------------------------------------------


def _ts_code_to_qt(ts_code: str) -> str | None:
    """600000.SH -> sh600000；000001.SZ -> sz000001；688... 也走 sh。"""
    if not ts_code or "." not in ts_code:
        return None
    symbol, suffix = ts_code.split(".", 1)
    suffix = suffix.upper()
    if suffix == "SH":
        return f"sh{symbol}"
    if suffix == "SZ":
        return f"sz{symbol}"
    if suffix == "BJ":
        return f"bj{symbol}"
    return None


def _qt_to_ts_code(qt_code: str) -> str:
    """sh600000 -> 600000.SH。"""
    qt_code = qt_code.lower()
    if qt_code.startswith("sh"):
        return f"{qt_code[2:]}.SH"
    if qt_code.startswith("sz"):
        return f"{qt_code[2:]}.SZ"
    if qt_code.startswith("bj"):
        return f"{qt_code[2:]}.BJ"
    return qt_code.upper()


def _http_get(url: str, *, timeout: int = 8) -> bytes:
    response = get_shared_http_client().request(
        "GET",
        url,
        headers={
            "User-Agent": UA,
            "Accept": "*/*",
            "Accept-Encoding": "gzip",
            "Referer": "https://gu.qq.com/",
        },
        timeout=timeout,
    )
    raw = response.content
    if response.headers.get("Content-Encoding", "").lower() == "gzip" and raw.startswith(b"\x1f\x8b"):
        raw = gzip.decompress(raw)
    return raw


def _decode(raw: bytes) -> str:
    """腾讯返回是 GBK；用 errors=replace 兜底保护奇异字符。"""
    try:
        return raw.decode("gbk")
    except UnicodeDecodeError:
        return raw.decode("gbk", errors="replace")


# 解析单行 v_xxx="..."；非贪婪匹配
_LINE_RE = re.compile(r'v_([a-zA-Z0-9]+)="([^"]*)"')


def _parse_quote_time(s: str) -> datetime | None:
    s = (s or "").strip()
    if len(s) < 14:
        return None
    try:
        return datetime.strptime(s[:14], "%Y%m%d%H%M%S")
    except ValueError:
        return None


def _parse_one(qt_code: str, payload: str) -> RealtimeQuote:
    """解析单条腾讯报价行。

    停牌股票通常 price=pre_close 但 volume=0；这里只看 status：
      - 字段不足 / price=None → ERROR
      - price=0 且 volume=0 且 limit_up=0 → SUSPENDED（极少见）
    """
    ts_code = _qt_to_ts_code(qt_code)
    fields = payload.split("~")
    if len(fields) < 40:
        return RealtimeQuote(
            ts_code=ts_code,
            name=None,
            price=None,
            pre_close=None,
            open=None,
            high=None,
            low=None,
            chg=None,
            pct_chg=None,
            volume=None,
            amount=None,
            turnover=None,
            pe_ttm=None,
            pb=None,
            total_mv=None,
            circ_mv=None,
            limit_up=None,
            limit_down=None,
            amplitude=None,
            quote_time=None,
            status="NOT_FOUND",
        )

    # 帮助函数
    def f(idx: int) -> float | None:
        if idx >= len(fields):
            return None
        return _to_float(fields[idx])

    name = (fields[1] or "").strip() or None
    price = f(3)
    pre_close = f(4)
    open_p = f(5)
    volume_lots = f(6)
    quote_time = _parse_quote_time(fields[30] if len(fields) > 30 else "")
    chg = f(31)
    pct_chg = f(32)
    high = f(33)
    low = f(34)
    amount_wan = f(37)
    turnover = f(38)
    pe_ttm = f(39)
    amplitude = f(43)
    circ_mv_yi = f(44)
    total_mv_yi = f(45)
    pb = f(46)
    limit_up = f(47)
    limit_down = f(48)

    volume = volume_lots * 100 if volume_lots is not None else None  # 手 → 股
    amount = amount_wan * 1e4 if amount_wan is not None else None  # 万元 → 元
    total_mv = total_mv_yi * 1e8 if total_mv_yi is not None else None  # 亿元 → 元
    circ_mv = circ_mv_yi * 1e8 if circ_mv_yi is not None else None

    no_trading_fields = all(value in (None, 0) for value in (volume, amount, open_p, high, low))
    status = "OK"
    if (
        (price in (None, 0) and volume in (None, 0))
        or (price is not None and price > 0 and price == pre_close and no_trading_fields)
    ):
        status = "SUSPENDED"

    return RealtimeQuote(
        ts_code=ts_code,
        name=name,
        price=price,
        pre_close=pre_close,
        open=open_p,
        high=high,
        low=low,
        chg=chg,
        pct_chg=pct_chg,
        volume=volume,
        amount=amount,
        turnover=turnover,
        pe_ttm=pe_ttm,
        pb=pb,
        total_mv=total_mv,
        circ_mv=circ_mv,
        limit_up=limit_up,
        limit_down=limit_down,
        amplitude=amplitude,
        quote_time=quote_time,
        status=status,
    )


# ---------------------------------------------------------------------------
# 公共 API
# ---------------------------------------------------------------------------


# 单次请求 ≤ 40 只票（URL 长度 + 接口稳定性考虑）
_BATCH_SIZE = 40


def _chunked(seq: list[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def fetch_realtime_quotes(ts_codes: list[str]) -> list[dict[str, Any]]:
    """Batch quote reader with a canonical per-upstream-batch shared cache."""
    if not ts_codes:
        return []
    canonical = sorted(
        {
            _qt_to_ts_code(qt)
            for code in ts_codes
            if (qt := _ts_code_to_qt(str(code))) is not None
        }
    )
    rows_by_code: dict[str, dict[str, Any]] = {}
    for batch in _chunked(canonical, _BATCH_SIZE):
        loaded = load_live_success(
            cache_key("tencent_realtime_quotes", *batch),
            lambda batch=batch: _fetch_realtime_quotes_uncached(batch),
            ttl_seconds=REALTIME_QUOTE_CACHE_TTL_SECONDS,
            is_success=_quote_batch_success,
        )
        for row in loaded.value if isinstance(loaded.value, list) else []:
            if isinstance(row, dict) and row.get("ts_code"):
                rows_by_code[str(row["ts_code"]).upper()] = row

    out: list[dict[str, Any]] = []
    for raw_code in ts_codes:
        code = str(raw_code)
        qt = _ts_code_to_qt(code)
        if not qt:
            out.append(_error_quote(code, reason="invalid ts_code").to_dict())
            continue
        normalized = _qt_to_ts_code(qt)
        out.append(rows_by_code.get(normalized) or _error_quote(normalized, reason="missing").to_dict())
    return out


def _fetch_realtime_quotes_uncached(ts_codes: list[str]) -> list[dict[str, Any]]:
    """批量拉实时行情。

    自动按 40 只一批分片；失败的批次不抛异常，记录 status=ERROR。
    """
    if not ts_codes:
        return []

    # 去重 + 转腾讯码 + 保留对应关系
    qt_codes: list[str] = []
    seen: set[str] = set()
    for code in ts_codes:
        qt = _ts_code_to_qt(code)
        if not qt or qt in seen:
            continue
        seen.add(qt)
        qt_codes.append(qt)

    results: dict[str, RealtimeQuote] = {}

    for batch in _chunked(qt_codes, _BATCH_SIZE):
        query = ",".join(batch)
        url = URL.format(query=query)
        try:
            raw = _http_get(url)
        except (HttpClientError, TimeoutError) as exc:
            logger.warning("tencent_quote http fail: %s", exc)
            for qt in batch:
                results[qt] = _error_quote(_qt_to_ts_code(qt), reason=str(exc))
            continue
        text = _decode(raw)
        # 解析每行
        found_in_batch: set[str] = set()
        for m in _LINE_RE.finditer(text):
            qt = m.group(1).lower()
            payload = m.group(2)
            if not payload:
                results[qt] = _error_quote(_qt_to_ts_code(qt), reason="empty payload")
                found_in_batch.add(qt)
                continue
            results[qt] = _parse_one(qt, payload)
            found_in_batch.add(qt)
        # 未返回的批次内股票
        for qt in batch:
            if qt not in found_in_batch:
                results[qt] = _error_quote(_qt_to_ts_code(qt), reason="no payload")
        # 微小限速
        time.sleep(0.05)

    # 按入参顺序输出
    out: list[dict[str, Any]] = []
    for code in ts_codes:
        qt = _ts_code_to_qt(code)
        if not qt:
            out.append(_error_quote(code, reason="invalid ts_code").to_dict())
            continue
        q = results.get(qt) or _error_quote(code, reason="missing")
        out.append(q.to_dict())
    return out


def _quote_batch_success(value: Any) -> bool:
    return bool(value) and isinstance(value, list) and all(
        isinstance(row, dict) and row.get("status") in {"OK", "SUSPENDED"}
        for row in value
    )


def fetch_realtime_quote(ts_code: str) -> dict[str, Any] | None:
    """单只股票实时行情。NOT_FOUND/ERROR 时也返回 dict（status 字段标识）。"""
    rows = fetch_realtime_quotes([ts_code])
    return rows[0] if rows else None


def _error_quote(ts_code: str, *, reason: str) -> RealtimeQuote:
    return RealtimeQuote(
        ts_code=ts_code,
        name=None,
        price=None,
        pre_close=None,
        open=None,
        high=None,
        low=None,
        chg=None,
        pct_chg=None,
        volume=None,
        amount=None,
        turnover=None,
        pe_ttm=None,
        pb=None,
        total_mv=None,
        circ_mv=None,
        limit_up=None,
        limit_down=None,
        amplitude=None,
        quote_time=None,
        status=f"ERROR:{reason[:60]}",
    )
