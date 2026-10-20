"""Shared accounting invariants for account trades and manual cash flows."""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Any


ZERO = Decimal("0")


class AccountLedgerValidationError(ValueError):
    """A client-correctable ledger violation exposed as HTTP 422 by the route."""

    def __init__(self, detail: dict[str, Any]) -> None:
        self.detail = detail
        super().__init__(str(detail.get("message") or detail.get("code") or "invalid ledger entry"))


class CashFlowType(str, Enum):
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    TRANSFER_IN = "TRANSFER_IN"
    TRANSFER_OUT = "TRANSFER_OUT"
    DIVIDEND = "DIVIDEND"
    INTEREST = "INTEREST"
    FEE = "FEE"
    TAX = "TAX"
    OTHER = "OTHER"


_CASH_FLOW_ALIASES = {
    "DEPOSIT": CashFlowType.DEPOSIT,
    "CASH_IN": CashFlowType.DEPOSIT,
    "入金": CashFlowType.DEPOSIT,
    "充值": CashFlowType.DEPOSIT,
    "WITHDRAWAL": CashFlowType.WITHDRAWAL,
    "CASH_OUT": CashFlowType.WITHDRAWAL,
    "出金": CashFlowType.WITHDRAWAL,
    "提现": CashFlowType.WITHDRAWAL,
    "TRANSFER_IN": CashFlowType.TRANSFER_IN,
    "转入": CashFlowType.TRANSFER_IN,
    "银证转入": CashFlowType.TRANSFER_IN,
    "TRANSFER_OUT": CashFlowType.TRANSFER_OUT,
    "转出": CashFlowType.TRANSFER_OUT,
    "银证转出": CashFlowType.TRANSFER_OUT,
    "DIVIDEND": CashFlowType.DIVIDEND,
    "分红": CashFlowType.DIVIDEND,
    "红利": CashFlowType.DIVIDEND,
    "INTEREST": CashFlowType.INTEREST,
    "利息": CashFlowType.INTEREST,
    "FEE": CashFlowType.FEE,
    "COMMISSION": CashFlowType.FEE,
    "手续费": CashFlowType.FEE,
    "佣金": CashFlowType.FEE,
    "TAX": CashFlowType.TAX,
    "税": CashFlowType.TAX,
    "税费": CashFlowType.TAX,
    "印花税": CashFlowType.TAX,
}

_CASH_FLOW_DIRECTIONS = {
    CashFlowType.DEPOSIT: 1,
    CashFlowType.TRANSFER_IN: 1,
    CashFlowType.DIVIDEND: 1,
    CashFlowType.INTEREST: 1,
    CashFlowType.WITHDRAWAL: -1,
    CashFlowType.TRANSFER_OUT: -1,
    CashFlowType.FEE: -1,
    CashFlowType.TAX: -1,
    CashFlowType.OTHER: 0,
}


def classify_cash_flow_type(flow_type: Any) -> CashFlowType:
    normalized = str(flow_type or "").strip().upper().replace("-", "_").replace(" ", "_")
    return _CASH_FLOW_ALIASES.get(normalized, CashFlowType.OTHER)


def signed_cash_flow_amount(flow_type: Any, amount: Any) -> Decimal:
    value = Decimal(str(amount or 0))
    direction = _CASH_FLOW_DIRECTIONS[classify_cash_flow_type(flow_type)]
    if direction > 0:
        return abs(value)
    if direction < 0:
        return -abs(value)
    return value


def summarize_cash_flows(
    flows: list[dict[str, Any]],
    *,
    trade_cash_delta: Any = ZERO,
) -> dict[str, Any]:
    by_type: dict[str, Decimal] = {}
    inflow = ZERO
    outflow = ZERO
    for flow in flows:
        canonical_type = classify_cash_flow_type(flow.get("flow_type")).value
        signed = signed_cash_flow_amount(flow.get("flow_type"), flow.get("amount"))
        by_type[canonical_type] = by_type.get(canonical_type, ZERO) + signed
        if signed >= ZERO:
            inflow += signed
        else:
            outflow += signed
    manual_net = inflow + outflow
    trade_delta = Decimal(str(trade_cash_delta or 0))
    return {
        "count": len(flows),
        "by_type": dict(sorted(by_type.items())),
        "inflow": inflow,
        "outflow": outflow,
        "net": manual_net,
        "manual_cash_balance": manual_net,
        "trade_cash_delta": trade_delta,
        "current_cash": manual_net + trade_delta,
    }


def trade_gross_amount(trade: dict[str, Any]) -> Decimal:
    amount = trade.get("amount")
    if amount is not None:
        return Decimal(str(amount))
    return Decimal(str(trade.get("price") or 0)) * Decimal(str(trade.get("quantity") or 0))


def validate_trade_amount(
    *,
    price: Any,
    quantity: Any,
    amount: Any,
    tolerance_ratio: Any,
) -> Decimal:
    price_value = Decimal(str(price))
    quantity_value = Decimal(str(quantity))
    expected = price_value * quantity_value
    if price_value <= ZERO or quantity_value <= ZERO:
        raise ValueError("price and quantity must be positive")
    if amount is None:
        return expected
    supplied = Decimal(str(amount))
    if supplied < ZERO:
        raise AccountLedgerValidationError(
            {
                "code": "NEGATIVE_TRADE_AMOUNT",
                "message": "amount must be non-negative",
                "amount": float(supplied),
                "expected_amount": float(expected),
            }
        )
    tolerance = Decimal(str(tolerance_ratio))
    if tolerance < ZERO:
        raise ValueError("trade amount tolerance must be non-negative")
    deviation = abs(supplied - expected) / expected
    if deviation > tolerance:
        raise AccountLedgerValidationError(
            {
                "code": "TRADE_AMOUNT_MISMATCH",
                "message": "amount differs from price * quantity beyond tolerance",
                "amount": float(supplied),
                "expected_amount": float(expected),
                "tolerance_ratio": float(tolerance),
            }
        )
    return supplied


def validate_sell_quantity(*, requested_quantity: Any, available_quantity: Any) -> None:
    requested = Decimal(str(requested_quantity))
    available = Decimal(str(available_quantity or 0))
    if requested > available:
        raise AccountLedgerValidationError(
            {
                "code": "INSUFFICIENT_AVAILABLE_QUANTITY",
                "message": "sell quantity exceeds available position quantity",
                "requested_quantity": float(requested),
                "available_quantity": float(available),
            }
        )
