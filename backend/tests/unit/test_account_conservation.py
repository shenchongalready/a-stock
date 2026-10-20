from __future__ import annotations

import random
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from src.api import account_workspace_routes as routes
from src.services.account import account_attribution_service as attribution
from src.services.account import account_workspace_service as workspace
from src.services.account.accounting import (
    AccountLedgerValidationError,
    summarize_cash_flows,
    validate_trade_amount,
)


pytestmark = pytest.mark.unit


def _trade_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "ts_code": "000001.SZ",
        "stock_name": "平安银行",
        "trade_date": date(2026, 7, 17),
        "trade_time": None,
        "side": "BUY",
        "price": Decimal("10"),
        "quantity": Decimal("10"),
        "amount": None,
        "fee": Decimal("0"),
        "tax": Decimal("0"),
        "external_id": None,
        "reason": None,
        "plan": None,
        "market_context": None,
        "emotion_score": None,
        "confidence_score": None,
        "source": "MANUAL",
    }
    payload.update(overrides)
    return payload


def test_create_trade_rejects_entire_oversell_before_insert(monkeypatch: pytest.MonkeyPatch) -> None:
    session = object()

    @contextmanager
    def fake_session_scope():
        yield session

    inserted = False

    def forbidden_insert(*args, **kwargs):
        nonlocal inserted
        inserted = True
        raise AssertionError("oversell must be rejected before INSERT")

    monkeypatch.setattr(workspace, "session_scope", fake_session_scope)
    monkeypatch.setattr(workspace, "_owned_account", lambda *args, **kwargs: {"id": 11})
    monkeypatch.setattr(workspace, "_available_quantity_for_update", lambda *args, **kwargs: Decimal("10"))
    monkeypatch.setattr(workspace, "insert_account_trade", forbidden_insert)

    with pytest.raises(AccountLedgerValidationError) as exc_info:
        workspace.create_trade(
            7,
            11,
            _trade_payload(side="SELL", quantity=Decimal("11"), amount=Decimal("110")),
        )

    assert exc_info.value.detail == {
        "code": "INSUFFICIENT_AVAILABLE_QUANTITY",
        "message": "sell quantity exceeds available position quantity",
        "requested_quantity": 11.0,
        "available_quantity": 10.0,
    }
    assert inserted is False


def test_create_trade_route_exposes_structured_422(monkeypatch: pytest.MonkeyPatch) -> None:
    detail = {
        "code": "INSUFFICIENT_AVAILABLE_QUANTITY",
        "available_quantity": 10.0,
        "requested_quantity": 11.0,
    }

    def reject(*args, **kwargs):
        raise AccountLedgerValidationError(detail)

    monkeypatch.setattr(workspace, "create_trade", reject)
    payload = routes.TradeCreate.model_validate(_trade_payload(side="SELL", quantity=11, amount=110))

    with pytest.raises(HTTPException) as exc_info:
        routes.create_trade_api(11, payload, SimpleNamespace(id=7))

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == detail


def test_historical_replay_fails_loudly_on_oversell() -> None:
    with pytest.raises(AccountLedgerValidationError) as exc_info:
        workspace.replay_account_positions(
            [
                _trade_payload(side="BUY", quantity=10, amount=100),
                _trade_payload(side="SELL", quantity=11, amount=110),
            ]
        )

    assert exc_info.value.detail["available_quantity"] == 10.0


def test_negative_amount_is_rejected_by_api_and_service_validator() -> None:
    with pytest.raises(ValidationError):
        routes.TradeCreate.model_validate(_trade_payload(amount=Decimal("-1")))

    with pytest.raises(AccountLedgerValidationError) as exc_info:
        validate_trade_amount(price=10, quantity=10, amount=-1, tolerance_ratio="0.005")

    assert exc_info.value.detail["code"] == "NEGATIVE_TRADE_AMOUNT"


def test_amount_tolerance_boundary_is_inclusive_and_missing_amount_derives() -> None:
    expected = Decimal("1000")

    assert validate_trade_amount(price=10, quantity=100, amount=None, tolerance_ratio="0.005") == expected
    assert validate_trade_amount(price=10, quantity=100, amount="1005", tolerance_ratio="0.005") == Decimal("1005")
    with pytest.raises(AccountLedgerValidationError) as exc_info:
        validate_trade_amount(price=10, quantity=100, amount="1005.01", tolerance_ratio="0.005")
    assert exc_info.value.detail["code"] == "TRADE_AMOUNT_MISMATCH"
    assert exc_info.value.detail["amount"] == 1005.01
    assert exc_info.value.detail["expected_amount"] == 1000.0


@pytest.mark.parametrize("flow_type,amount", [("出金", "-100"), ("WITHDRAWAL", "100")])
def test_chinese_and_english_withdrawal_have_same_sign_in_both_paths(flow_type: str, amount: str) -> None:
    flow = {"flow_type": flow_type, "amount": Decimal(amount), "flow_date": date(2026, 7, 1)}

    summary = summarize_cash_flows([flow])
    historical_cash = attribution._cash_as_of([flow], [], date(2026, 7, 2))

    assert summary["by_type"] == {"WITHDRAWAL": Decimal("-100")}
    assert summary["net"] == Decimal("-100")
    assert historical_cash == -100.0


def test_cash_flow_summary_aggregates_real_flows_and_separates_trade_cash() -> None:
    summary = summarize_cash_flows(
        [
            {"flow_type": "入金", "amount": Decimal("1000")},
            {"flow_type": "出金", "amount": Decimal("-100")},
            {"flow_type": "分红", "amount": Decimal("20")},
            {"flow_type": "手续费", "amount": Decimal("-5")},
        ],
        trade_cash_delta=Decimal("-400"),
    )

    assert summary["by_type"] == {
        "DEPOSIT": Decimal("1000"),
        "DIVIDEND": Decimal("20"),
        "FEE": Decimal("-5"),
        "WITHDRAWAL": Decimal("-100"),
    }
    assert summary["inflow"] == Decimal("1020")
    assert summary["outflow"] == Decimal("-105")
    assert summary["net"] == summary["manual_cash_balance"] == Decimal("915")
    assert summary["trade_cash_delta"] == Decimal("-400")
    assert summary["current_cash"] == Decimal("515")


def test_arbitrary_valid_trade_sequences_preserve_accounting_conservation() -> None:
    rng = random.Random(20260717)
    trades: list[dict[str, object]] = []
    available = {code: 0 for code in ("000001.SZ", "600000.SH", "300750.SZ")}

    for trade_id in range(1, 121):
        code = rng.choice(list(available))
        side = "BUY" if available[code] == 0 or rng.random() < 0.58 else "SELL"
        quantity = rng.randint(1, 50) if side == "BUY" else rng.randint(1, available[code])
        price = Decimal(rng.randint(500, 5000)) / Decimal("100")
        expected = price * quantity
        amount = expected if trade_id % 3 else expected * Decimal("1.004")
        fee = Decimal(rng.randint(0, 300)) / Decimal("100")
        tax = Decimal(rng.randint(0, 200)) / Decimal("100") if side == "SELL" else Decimal("0")
        trades.append(
            {
                "id": trade_id,
                "ts_code": code,
                "side": side,
                "quantity": Decimal(quantity),
                "price": price,
                "amount": amount,
                "fee": fee,
                "tax": tax,
            }
        )
        available[code] += quantity if side == "BUY" else -quantity

        positions = workspace.replay_account_positions(trades)
        effects = workspace.replay_account_trade_effects(trades)
        cash_delta = workspace.trade_cash_delta(trades)
        position_cost = sum((row["cost"] for row in positions.values()), Decimal("0"))
        realized_pnl = sum((effect["realized_pnl_delta"] for effect in effects), Decimal("0"))

        # Ledger money columns persist at NUMERIC(..., 4); repeating average-cost
        # divisions may differ below that storage precision, but not by one stored unit.
        assert (cash_delta + position_cost).quantize(Decimal("0.0001")) == realized_pnl.quantize(
            Decimal("0.0001")
        )
