"""Typed read-model entities for the market daily/quote subdomain (DM-2).

Pilot scope: the three TimescaleDB daily hypertables —
``ts_daily_quotes`` / ``ts_daily_basic`` / ``ts_adj_factors``. Fields mirror the
current DB schema exactly (introspected from ``information_schema``).

Same boundary contract as the account-ledger pilot (``src.domain.account_ledger``):
``from_row`` reads only the entity's own ``_COLUMNS`` (ignoring enrichment keys
like ``quote_source``), ``to_dict`` re-emits exactly those columns with the
DB-native value types preserved (``Decimal`` / ``date``), and the import-time
guard keeps ``_COLUMNS`` in sync with the dataclass fields. Frozen dataclasses,
no per-field coercion on the read path.

Read-only: these entities carry no write/insert helpers — the daily tables are
written by the timescale ingest mixins, which this subdomain does not touch.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal
from typing import Any, ClassVar, Mapping, TypeVar

T = TypeVar("T", bound="_QuoteRow")


class _QuoteRow:
    """Shared from_row/to_dict boundary for market-quote entities."""

    __slots__ = ()
    _COLUMNS: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def from_row(cls: type[T], row: Mapping[str, Any]) -> T:
        return cls(**{column: row.get(column) for column in cls._COLUMNS})  # type: ignore[call-arg]

    def to_dict(self) -> dict[str, Any]:
        return {column: getattr(self, column) for column in self._COLUMNS}


@dataclass(frozen=True, slots=True)
class DailyQuote(_QuoteRow):
    """A row of ``ts_daily_quotes`` (front-adjusted A-share daily OHLCV)."""

    ts_code: str
    trade_date: date
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None
    pre_close: Decimal | None
    pct_chg: Decimal | None
    vol: Decimal | None
    amount: Decimal | None
    ingest_batch_id: str | None

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "ts_code",
        "trade_date",
        "open",
        "high",
        "low",
        "close",
        "pre_close",
        "pct_chg",
        "vol",
        "amount",
        "ingest_batch_id",
    )


@dataclass(frozen=True, slots=True)
class DailyBasic(_QuoteRow):
    """A row of ``ts_daily_basic`` (daily valuation / turnover indicators)."""

    ts_code: str
    trade_date: date
    pe_ttm: Decimal | None
    pb: Decimal | None
    ps_ttm: Decimal | None
    total_mv: Decimal | None
    circ_mv: Decimal | None
    turnover_rate: Decimal | None
    ingest_batch_id: str | None
    close: Decimal | None
    turnover_rate_f: Decimal | None
    volume_ratio: Decimal | None
    pe: Decimal | None
    ps: Decimal | None
    dv_ratio: Decimal | None
    dv_ttm: Decimal | None
    total_share: Decimal | None
    float_share: Decimal | None
    free_share: Decimal | None

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "ts_code",
        "trade_date",
        "pe_ttm",
        "pb",
        "ps_ttm",
        "total_mv",
        "circ_mv",
        "turnover_rate",
        "ingest_batch_id",
        "close",
        "turnover_rate_f",
        "volume_ratio",
        "pe",
        "ps",
        "dv_ratio",
        "dv_ttm",
        "total_share",
        "float_share",
        "free_share",
    )


@dataclass(frozen=True, slots=True)
class AdjFactor(_QuoteRow):
    """A row of ``ts_adj_factors`` (cumulative adjustment factor)."""

    ts_code: str
    trade_date: date
    adj_factor: Decimal | None
    ingest_batch_id: str | None

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "ts_code",
        "trade_date",
        "adj_factor",
        "ingest_batch_id",
    )


def _assert_columns_match_fields() -> None:
    for entity in (DailyQuote, DailyBasic, AdjFactor):
        field_names = tuple(f.name for f in fields(entity))
        if field_names != entity._COLUMNS:
            raise AssertionError(
                f"{entity.__name__}: _COLUMNS {entity._COLUMNS} != dataclass fields {field_names}"
            )


_assert_columns_match_fields()
