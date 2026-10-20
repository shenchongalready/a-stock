"""Canonical market-data unit conversions.

Tushare intentionally exposes several compact units.  Storage keeps the raw
``daily`` quote units (amount=thousand CNY, vol=lots), while consumers use this
module to obtain CNY/shares.  ``moneyflow`` is normalized to CNY at ingestion.
"""
from __future__ import annotations

import math
from typing import Any


_EQUITY_CN = {"equity_cn", "cn_equity", "tushare_daily"}
_NATIVE = {"native", "equity_us", "equity_hk", "crypto", "futures"}


def amount_to_yuan(value: Any, *, market: str = "equity_cn") -> Any:
    """Convert quote amount to CNY; Tushare A-share ``daily.amount`` is 千元."""

    return _scale(value, _market_factor(market, equity_cn=1000))


def vol_to_shares(value: Any, *, market: str = "equity_cn") -> Any:
    """Convert quote volume to shares; Tushare A-share ``daily.vol`` is 手."""

    return _scale(value, _market_factor(market, equity_cn=100))


def vwap_from_amount_vol(amount: Any, vol: Any, *, market: str = "equity_cn") -> float | None:
    """Return VWAP in currency/share for one scalar quote row."""

    amount_value = _finite_float(amount)
    vol_value = _finite_float(vol)
    if amount_value is None or vol_value is None or vol_value <= 0:
        return None
    amount_yuan = float(amount_to_yuan(amount_value, market=market))
    shares = float(vol_to_shares(vol_value, market=market))
    return amount_yuan / shares if shares > 0 else None


def moneyflow_to_yuan(value: Any, *, provider: str = "tushare") -> Any:
    """Normalize provider fund-flow amounts to CNY.

    Tushare ``moneyflow`` uses 万元. Eastmoney flow endpoints already use 元.
    """

    provider_key = str(provider or "").strip().lower()
    if provider_key in {"tushare", "tushare_moneyflow"}:
        return _scale(value, 10_000)
    if provider_key in {"eastmoney", "native"}:
        return value
    raise ValueError(f"unsupported moneyflow provider: {provider}")


def cn_amount_to_yi(value: Any, *, unit: str | None) -> float | None:
    """Normalize a scalar Chinese money amount to 亿元 (research consensus)."""

    number = _finite_float(value)
    if number is None:
        return None
    normalized = str(unit or "").strip()
    if normalized in {"亿", "亿元"}:
        return number
    if normalized in {"万", "万元"}:
        return number / 10_000.0
    if normalized in {"百万", "百万元"}:
        return number / 100.0
    if normalized in {"元", "人民币元"}:
        return number / 100_000_000.0
    return number


def _market_factor(market: str, *, equity_cn: int) -> int:
    key = str(market or "").strip().lower()
    if key in _EQUITY_CN:
        return equity_cn
    if key in _NATIVE:
        return 1
    raise ValueError(f"unsupported market unit profile: {market}")


def _scale(value: Any, factor: int) -> Any:
    if value is None:
        return None
    return value * factor


def _finite_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


__all__ = [
    "amount_to_yuan",
    "cn_amount_to_yi",
    "moneyflow_to_yuan",
    "vol_to_shares",
    "vwap_from_amount_vol",
]
