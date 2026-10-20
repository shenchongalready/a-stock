"""Typed read-only repository for the market daily/quote subdomain (DM-2).

Base-table reads for ``ts_daily_quotes`` / ``ts_daily_basic`` / ``ts_adj_factors``
return typed entities (``src.domain.market_quote``); each has a thin
``*_as_dict(s)`` facade returning the legacy column-keyed dict shape.

Read-only. The ``ts_daily_quotes`` readers replicate, byte-for-byte, the date
boundaries / ordering / LIMIT / ``ts_code.upper()`` of the existing timescale
read methods so behaviour (and PIT semantics — no look-ahead) is unchanged; the
only difference is they project the full row (``SELECT *``) and return a typed
entity instead of a 3-column dict. Writes and analytical SQL live elsewhere and
are out of scope.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from src.domain.market_quote import AdjFactor, DailyQuote
from src.infrastructure.postgres import fetch_all, fetch_one


# ---- ts_daily_quotes -----------------------------------------------------

def base_quote(ts_code: str, event_date: date) -> DailyQuote | None:
    """Most recent quote on/before ``event_date`` (replaces store.base_quote)."""
    row = fetch_one(
        """
        SELECT * FROM ts_daily_quotes
        WHERE ts_code = :ts_code AND trade_date <= :event_date
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        {"ts_code": ts_code.upper(), "event_date": event_date},
    )
    return DailyQuote.from_row(row) if row else None


def quote_before(ts_code: str, trade_date: date) -> DailyQuote | None:
    """Most recent quote strictly before ``trade_date``."""
    row = fetch_one(
        """
        SELECT * FROM ts_daily_quotes
        WHERE ts_code = :ts_code AND trade_date < :trade_date
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        {"ts_code": ts_code.upper(), "trade_date": trade_date},
    )
    return DailyQuote.from_row(row) if row else None


def quote_on_or_after(ts_code: str, trade_date: date) -> DailyQuote | None:
    """Earliest quote on/after ``trade_date``."""
    row = fetch_one(
        """
        SELECT * FROM ts_daily_quotes
        WHERE ts_code = :ts_code AND trade_date >= :trade_date
        ORDER BY trade_date ASC
        LIMIT 1
        """,
        {"ts_code": ts_code.upper(), "trade_date": trade_date},
    )
    return DailyQuote.from_row(row) if row else None


def quotes_on_or_after(ts_code: str, trade_date: date, limit: int) -> list[DailyQuote]:
    """``limit`` quotes on/after ``trade_date``, ascending."""
    rows = fetch_all(
        """
        SELECT * FROM ts_daily_quotes
        WHERE ts_code = :ts_code AND trade_date >= :trade_date
        ORDER BY trade_date ASC
        LIMIT :limit
        """,
        {"ts_code": ts_code.upper(), "trade_date": trade_date, "limit": int(limit)},
    )
    return [DailyQuote.from_row(row) for row in rows]


def future_quotes(ts_code: str, base_trade_date: date, limit: int) -> list[DailyQuote]:
    """``limit`` quotes strictly after ``base_trade_date``, ascending."""
    rows = fetch_all(
        """
        SELECT * FROM ts_daily_quotes
        WHERE ts_code = :ts_code AND trade_date > :base_trade_date
        ORDER BY trade_date ASC
        LIMIT :limit
        """,
        {"ts_code": ts_code.upper(), "base_trade_date": base_trade_date, "limit": int(limit)},
    )
    return [DailyQuote.from_row(row) for row in rows]


def quotes_between(ts_code: str, start_date: date, end_date: date) -> list[DailyQuote]:
    """All quotes in ``[start_date, end_date]`` inclusive, ascending."""
    rows = fetch_all(
        """
        SELECT * FROM ts_daily_quotes
        WHERE ts_code = :ts_code AND trade_date BETWEEN :start_date AND :end_date
        ORDER BY trade_date ASC
        """,
        {"ts_code": ts_code.upper(), "start_date": start_date, "end_date": end_date},
    )
    return [DailyQuote.from_row(row) for row in rows]


# ---- ts_daily_basic ------------------------------------------------------

# ---- ts_adj_factors ------------------------------------------------------

def latest_adj_factor(ts_code: str, on_or_before: date) -> AdjFactor | None:
    row = fetch_one(
        """
        SELECT * FROM ts_adj_factors
        WHERE ts_code = :ts_code AND trade_date <= :on_or_before
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        {"ts_code": ts_code.upper(), "on_or_before": on_or_before},
    )
    return AdjFactor.from_row(row) if row else None


def adj_factors_between(ts_code: str, start_date: date, end_date: date) -> list[AdjFactor]:
    """闭区间 [start_date, end_date] 的复权因子,升序(ES-2 事件反应窗批读·每 impact 一次)。"""
    rows = fetch_all(
        """
        SELECT * FROM ts_adj_factors
        WHERE ts_code = :ts_code AND trade_date BETWEEN :start_date AND :end_date
        ORDER BY trade_date ASC
        """,
        {"ts_code": ts_code.upper(), "start_date": start_date, "end_date": end_date},
    )
    return [AdjFactor.from_row(row) for row in rows]


# ---- thin dict facades (legacy shape for un-migrated consumers) ----------

def base_quote_as_dict(ts_code: str, event_date: date) -> dict[str, Any] | None:
    quote = base_quote(ts_code, event_date)
    return quote.to_dict() if quote else None


def future_quotes_as_dicts(ts_code: str, base_trade_date: date, limit: int) -> list[dict[str, Any]]:
    return [quote.to_dict() for quote in future_quotes(ts_code, base_trade_date, limit)]


