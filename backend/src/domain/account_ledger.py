"""Typed entities for the account-ledger subdomain (DOMAIN-MODEL-001 DM-1).

Pilot scope: the four live account-ledger tables (post DM-4 P2) —
``investment_accounts`` / ``account_positions`` / ``account_trades`` /
``account_cash_flows``. Fields mirror the current DB schema exactly.

Conversion boundary is centralised here:
  * ``Entity.from_row(row)`` — build an entity from a DB row mapping. Extra keys
    on the row (join columns like ``account_name``, computed/realtime fields)
    are ignored, so an entity can be parsed out of an enriched ``SELECT t.*, ...``
    result without losing the enrichment (the caller re-attaches it).
  * ``entity.to_dict()`` — emit exactly the table columns, with the original
    DB-native value types preserved (``Decimal`` / ``date`` / ``datetime`` /
    jsonb ``dict``). ``Entity.from_row(row).to_dict()`` round-trips the table
    portion of ``row`` byte-for-byte, which is what lets repos hand a thin dict
    facade back to existing consumers without changing the response shape.

These are frozen dataclasses (not pydantic) on purpose: no per-field coercion or
validation runs on the hot read path, so dict→entity→dict is a plain attribute
copy. ``from_row`` trusts the driver's types and does not coerce.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, ClassVar, Mapping, TypeVar

T = TypeVar("T", bound="_LedgerRow")


class _LedgerRow:
    """Shared from_row/to_dict boundary for ledger entities.

    ``_COLUMNS`` is the ordered tuple of DB column names backing the entity;
    it must match the dataclass field names one-for-one.
    """

    __slots__ = ()
    _COLUMNS: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def from_row(cls: type[T], row: Mapping[str, Any]) -> T:
        return cls(**{column: row.get(column) for column in cls._COLUMNS})  # type: ignore[call-arg]

    def to_dict(self) -> dict[str, Any]:
        return {column: getattr(self, column) for column in self._COLUMNS}


@dataclass(frozen=True, slots=True)
class Account(_LedgerRow):
    """A row of ``investment_accounts``."""

    id: int
    legacy_account_id: int | None
    user_id: int
    broker_name: str
    account_name: str
    account_no_masked: str | None
    currency: str
    status: str
    created_at: datetime
    updated_at: datetime
    account_type: str
    metadata: dict[str, Any]

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id",
        "legacy_account_id",
        "user_id",
        "broker_name",
        "account_name",
        "account_no_masked",
        "currency",
        "status",
        "created_at",
        "updated_at",
        "account_type",
        "metadata",
    )


@dataclass(frozen=True, slots=True)
class Position(_LedgerRow):
    """A row of ``account_positions``."""

    id: int
    user_id: int
    account_id: int
    ts_code: str
    stock_name: str | None
    quantity: Decimal
    available_quantity: Decimal
    avg_cost: Decimal
    latest_price: Decimal | None
    market_value: Decimal | None
    status: str
    created_at: datetime
    updated_at: datetime
    floating_pnl: Decimal | None
    target_price: Decimal | None
    stop_loss_price: Decimal | None
    strategy_tags: str | None
    watch_conditions: str | None
    realized_pnl: Decimal

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id",
        "user_id",
        "account_id",
        "ts_code",
        "stock_name",
        "quantity",
        "available_quantity",
        "avg_cost",
        "latest_price",
        "market_value",
        "status",
        "created_at",
        "updated_at",
        "floating_pnl",
        "target_price",
        "stop_loss_price",
        "strategy_tags",
        "watch_conditions",
        "realized_pnl",
    )


@dataclass(frozen=True, slots=True)
class Trade(_LedgerRow):
    """A row of ``account_trades``."""

    id: int
    user_id: int
    account_id: int
    ts_code: str
    stock_name: str | None
    trade_date: date
    trade_time: time | None
    side: str
    price: Decimal
    quantity: Decimal
    amount: Decimal
    fee: Decimal
    tax: Decimal
    external_id: str | None
    created_at: datetime
    updated_at: datetime
    reason: str | None
    plan: str | None
    market_context: str | None
    emotion_score: int | None
    confidence_score: int | None
    source: str
    status: str
    import_batch_id: int | None
    trade_fingerprint: str | None

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id",
        "user_id",
        "account_id",
        "ts_code",
        "stock_name",
        "trade_date",
        "trade_time",
        "side",
        "price",
        "quantity",
        "amount",
        "fee",
        "tax",
        "external_id",
        "created_at",
        "updated_at",
        "reason",
        "plan",
        "market_context",
        "emotion_score",
        "confidence_score",
        "source",
        "status",
        "import_batch_id",
        "trade_fingerprint",
    )


@dataclass(frozen=True, slots=True)
class CashFlow(_LedgerRow):
    """A row of ``account_cash_flows``."""

    id: int
    user_id: int
    account_id: int | None
    flow_type: str
    flow_date: date
    amount: Decimal
    currency: str
    ts_code: str | None
    note: str | None
    created_at: datetime
    updated_at: datetime
    source: str
    status: str

    _COLUMNS: ClassVar[tuple[str, ...]] = (
        "id",
        "user_id",
        "account_id",
        "flow_type",
        "flow_date",
        "amount",
        "currency",
        "ts_code",
        "note",
        "created_at",
        "updated_at",
        "source",
        "status",
    )


def _assert_columns_match_fields() -> None:
    """Guard: every entity's ``_COLUMNS`` must equal its dataclass field names.

    Catches a column being added to the dataclass but not to ``_COLUMNS`` (or
    vice versa) at import time, so to_dict/from_row never silently drop a field.
    """

    for entity in (Account, Position, Trade, CashFlow):
        field_names = tuple(f.name for f in fields(entity))
        if field_names != entity._COLUMNS:
            raise AssertionError(
                f"{entity.__name__}: _COLUMNS {entity._COLUMNS} != dataclass fields {field_names}"
            )


_assert_columns_match_fields()
