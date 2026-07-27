"""Adapted from HKUDS/Vibe-Trading (MIT): backtest/loaders/mootdx_loader.py.

mootdx talks to Tongdaxin quote servers over raw TCP. This provider therefore
does not use the project HTTP client, but every socket path is guarded with an
explicit timeout.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
import socket
from src.services.shared.ts_code import code_to_ts_code
from typing import Any, Callable, Iterable


DEFAULT_TIMEOUT_SECONDS = 8
MOOTDX_SOURCE = "mootdx.tdx_tcp"

_FREQUENCIES = {
    "1M": "1m",
    "1MIN": "1m",
    "1MINUTE": "1m",
    "5M": "5m",
    "5MIN": "5m",
    "15M": "15m",
    "15MIN": "15m",
    "30M": "30m",
    "30MIN": "30m",
    "1H": "1h",
    "1D": "day",
    "D": "day",
    "DAY": "day",
    "1W": "week",
    "W": "week",
    "WEEK": "week",
    "1MO": "mon",
    "1MONTH": "mon",
    "MONTH": "mon",
}


class MootdxProviderError(RuntimeError):
    """Raised when mootdx cannot return usable quote rows."""


@contextmanager
def _socket_timeout(timeout_seconds: int | float):
    previous = socket.getdefaulttimeout()
    socket.setdefaulttimeout(float(timeout_seconds))
    try:
        yield
    finally:
        socket.setdefaulttimeout(previous)


def _normalize_ts_code(ts_code: str) -> str:
    value = (ts_code or "").strip().upper()
    if not value:
        raise ValueError("ts_code is required")
    # ST-2 案 B:委托 shared——旧无 BJ 变体开始补 BJ;5 基金段→SH 保持
    return code_to_ts_code(value)


def _symbol(ts_code: str) -> str:
    return _normalize_ts_code(ts_code).split(".", 1)[0]


def _frequency(value: str) -> str:
    key = str(value or "").strip().upper().replace("_", "").replace("-", "")
    if key not in _FREQUENCIES:
        raise ValueError(f"unsupported mootdx frequency: {value}")
    return _FREQUENCIES[key]


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    return Decimal(str(value))


def _row_time(row: dict[str, Any], index_value: Any = None) -> datetime | date | None:
    for key in ("datetime", "date", "time"):
        value = row.get(key)
        if value not in (None, ""):
            return _parse_time(value)
    if index_value not in (None, ""):
        return _parse_time(index_value)
    return None


def _parse_time(value: Any) -> datetime | date | None:
    if isinstance(value, (datetime, date)):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y%m%d%H%M", "%Y-%m-%d", "%Y%m%d"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.date() if fmt in ("%Y-%m-%d", "%Y%m%d") else parsed
        except ValueError:
            continue
    return None


def _records(frame: Any) -> list[tuple[dict[str, Any], Any]]:
    if frame is None:
        return []
    if hasattr(frame, "empty") and frame.empty:
        return []
    if hasattr(frame, "to_dict"):
        rows = frame.to_dict("records")
        index_values = list(getattr(frame, "index", []))
        return [(dict(row), index_values[idx] if idx < len(index_values) else None) for idx, row in enumerate(rows)]
    if isinstance(frame, Iterable):
        return [(dict(row), None) for row in frame]  # type: ignore[arg-type]
    return []


def _load_quotes_factory() -> Callable[..., Any]:
    try:
        from mootdx.quotes import Quotes
    except ImportError as exc:  # pragma: no cover - depends on optional package install
        raise MootdxProviderError("mootdx is not installed") from exc
    return Quotes.factory


class MootdxProvider:
    def __init__(
        self,
        *,
        timeout_seconds: int | float = DEFAULT_TIMEOUT_SECONDS,
        quotes_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.timeout_seconds = float(timeout_seconds)
        self._quotes_factory = quotes_factory

    def fetch_bars(self, ts_code: str, *, frequency: str = "1m", limit: int = 200) -> list[dict[str, Any]]:
        normalized = _normalize_ts_code(ts_code)
        resolved_frequency = _frequency(frequency)
        client = None
        try:
            with _socket_timeout(self.timeout_seconds):
                factory = self._quotes_factory or _load_quotes_factory()
                client = factory(market="std", timeout=self.timeout_seconds)
                frame = client.bars(symbol=_symbol(normalized), frequency=resolved_frequency, offset=min(int(limit), 800))
            # 日线才推导 pct_chg/pre_close(分钟/周月 bar 无「日涨跌幅」语义)
            rows = self._normalize_bars(normalized, frame, derive_daily_pct=(resolved_frequency == "day"))
            if not rows:
                raise MootdxProviderError(f"mootdx returned no bars for {normalized}")
            return rows
        except MootdxProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise MootdxProviderError(str(exc)[:300]) from exc
        finally:
            if client is not None and hasattr(client, "close"):
                client.close()

    def fetch_latest_minute_price(self, ts_code: str) -> dict[str, Any] | None:
        rows = self.fetch_bars(ts_code, frequency="1m", limit=16)
        latest = max(rows, key=lambda item: item.get("price_time") or datetime.min)
        if latest.get("price") is None:
            return None
        return {
            "ts_code": latest["ts_code"],
            "price": latest["price"],
            "price_time": latest.get("price_time"),
            "source": f"{MOOTDX_SOURCE}.1m",
        }

    def fetch_daily_quotes(
        self,
        ts_code: str,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 800,
    ) -> list[dict[str, Any]]:
        rows = self.fetch_bars(ts_code, frequency="1d", limit=limit)
        out: list[dict[str, Any]] = []
        for row in rows:
            trade_date = row.get("trade_date")
            if trade_date is None:
                continue
            if start_date and trade_date < start_date:
                continue
            if end_date and trade_date > end_date:
                continue
            out.append(row)
        return out

    @staticmethod
    def _normalize_bars(ts_code: str, frame: Any, *, derive_daily_pct: bool = False) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for raw, index_value in _records(frame):
            price_time = _row_time(raw, index_value)
            trade_date = price_time.date() if isinstance(price_time, datetime) else price_time
            rows.append(
                {
                    "ts_code": ts_code,
                    "trade_date": trade_date,
                    "price_time": price_time,
                    "open": _decimal(raw.get("open")),
                    "high": _decimal(raw.get("high")),
                    "low": _decimal(raw.get("low")),
                    "close": _decimal(raw.get("close")),
                    "price": _decimal(raw.get("close") if raw.get("close") is not None else raw.get("price")),
                    "pre_close": _decimal(raw.get("pre_close")),
                    "pct_chg": _decimal(raw.get("pct_chg")),
                    "vol": _decimal(raw.get("vol") if raw.get("vol") is not None else raw.get("volume")),
                    "amount": _decimal(raw.get("amount")),
                    "source": MOOTDX_SOURCE,
                }
            )
        if derive_daily_pct:
            MootdxProvider._derive_daily_pct_from_prev_close(rows)
        return rows

    @staticmethod
    def _derive_daily_pct_from_prev_close(rows: list[dict[str, Any]]) -> None:
        """MOOTDX-PCTCHG(2026-07-15):通达信只 OHLCV(pre_close/pct_chg 恒 None)→ fallback
        写 ts_daily_quotes 缺 pct_chg → 回测退 raw close 失真。从日线序列前一根 bar 推:
        pre_close[i]=close[i-1]·pct_chg[i]=(close[i]-close[i-1])/close[i-1]×100。
        ★口径:raw-derived——除权日仍失真(复权归信号侧·此处只求「有值别退 raw close」),
        source=MOOTDX_SOURCE 使下游可辨口径。序列首根无前值→None(诚实缺失);只补缺不覆盖;
        按 trade_date 排序取相邻(不信 frame 顺序);前收 0/缺 close 跳过(防除零)。"""
        dated = [row for row in rows if row.get("trade_date") is not None and row.get("close") is not None]
        dated.sort(key=lambda row: row["trade_date"])
        prev_close: Decimal | None = None
        for row in dated:
            if prev_close is not None:
                if row.get("pre_close") is None:
                    row["pre_close"] = prev_close
                if row.get("pct_chg") is None and prev_close != 0:
                    row["pct_chg"] = ((row["close"] - prev_close) / prev_close * 100).quantize(Decimal("0.0001"))
            prev_close = row["close"]
