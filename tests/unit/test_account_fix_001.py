from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from src.services.ops import decision_journal_service
from src.services.account import account_workspace_service as workspace
from src.services.account.account_workspace_service import (
    _recalculate_account,
    corporate_action_adjustment_context,
    replay_account_trade_effects,
    replay_account_positions,
    trade_cash_delta,
)


pytestmark = pytest.mark.unit


class _RowsResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> "_RowsResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _FakeSession:
    def __init__(self, trades: list[dict[str, Any]]) -> None:
        self.trades = trades
        self.statements: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _RowsResult:
        sql = str(statement)
        payload = params or {}
        self.statements.append((sql, payload))
        if "FROM account_trades" in sql:
            return _RowsResult(self.trades)
        return _RowsResult([])


def test_af1_migration_adds_realized_pnl_to_account_positions() -> None:
    migration = Path("alembic/versions/20260617_052_account_positions_realized_pnl.py").read_text(encoding="utf-8")

    assert 'revision = "20260617_052"' in migration
    assert 'down_revision = "20260617_051"' in migration
    assert '"account_positions"' in migration
    assert '"realized_pnl"' in migration
    assert "Numeric(20, 4)" in migration


def test_replay_keeps_realized_pnl_for_fully_closed_position() -> None:
    positions = replay_account_positions(
        [
            {"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "BUY", "quantity": 100, "price": 10, "fee": 1, "tax": 0},
            {"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "SELL", "quantity": 100, "price": 12, "fee": 1, "tax": 1},
        ]
    )

    row = positions["000001.SZ"]
    assert row["quantity"] == Decimal("0")
    assert row["cost"] == Decimal("0.00")
    assert row["realized_pnl"] == Decimal("197.00")


def test_recalculate_persists_realized_pnl_even_when_position_is_closed() -> None:
    session = _FakeSession(
        [
            {"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "BUY", "quantity": 100, "price": 10, "fee": 1, "tax": 0},
            {"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "SELL", "quantity": 100, "price": 12, "fee": 1, "tax": 1},
        ]
    )

    result = _recalculate_account(session, user_id=7, account_id=11)

    upserts = [params for sql, params in session.statements if "INSERT INTO account_positions" in sql]
    assert result == {"trades_replayed": 2, "positions_active": 0}
    assert len(upserts) == 1
    assert upserts[0]["quantity"] == Decimal("0")
    assert upserts[0]["available_quantity"] == Decimal("0")
    assert upserts[0]["avg_cost"] == Decimal("0")
    assert upserts[0]["realized_pnl"] == Decimal("197.00")
    assert upserts[0]["status"] == "CLOSED"


def test_af2_trade_cash_delta_debits_buys_and_credits_sells_with_fee_tax() -> None:
    delta = trade_cash_delta(
        [
            {"side": "BUY", "price": 10, "quantity": 100, "fee": 1, "tax": 0},
            {"side": "SELL", "price": 12, "quantity": 50, "fee": 0.5, "tax": 0.5},
        ]
    )

    assert delta == Decimal("-402.0")


def test_af2_account_cash_balance_is_manual_cash_plus_derived_trade_cash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace,
        "fetch_all",
        lambda sql, params: [
            {
                "id": 11,
                "cash_by_type": {"入金": Decimal("1000"), "出金": Decimal("-100")},
                "trade_cash_delta": Decimal("-401"),
            }
        ],
    )

    account = workspace.list_accounts(7)[0]
    source = Path("src/services/account/account_workspace_service.py").read_text(encoding="utf-8")

    assert account["manual_cash_balance"] == Decimal("900")
    assert account["trade_cash_delta"] == Decimal("-401")
    assert account["cash_balance"] == Decimal("499")
    # PERF-AUDIT ③ 下推后 FROM account_trades 后多了 WHERE account_id IN user_accounts;松绑断 表 + 分组在(下推细节见 test_list_accounts_pushdown)
    assert "FROM account_trades" in source and "GROUP BY account_id" in source
    assert "INSERT INTO account_cash_flows" in source
    assert "flow_type='TRADE'" not in source


def test_af3_corporate_action_policy_is_broker_statement_authority_with_missing_marker() -> None:
    context = corporate_action_adjustment_context(
        [{"ts_code": "000001.SZ", "side": "BUY", "quantity": 100, "price": 10}]
    )

    assert context["policy"] == "broker_statement_authority"
    assert context["system_adjustment_applied"] is False
    assert context["broker_statement_assumed_adjusted"] is True
    assert context["missing"] == ["corporate_action_event_breakdown"]


def test_af3_replay_exposes_corporate_action_policy_without_mutating_position() -> None:
    positions = replay_account_positions(
        [{"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "BUY", "quantity": 100, "price": 10}]
    )

    assert positions["000001.SZ"]["quantity"] == Decimal("100")
    assert positions["000001.SZ"]["corporate_action_adjustment"]["policy"] == "broker_statement_authority"


def test_af3_system_corporate_action_replay_is_rejected_to_prevent_double_adjustment() -> None:
    with pytest.raises(ValueError, match="adj_factors do not encode split/dividend cash components"):
        replay_account_positions(
            [{"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "BUY", "quantity": 100, "price": 10}],
            apply_corporate_actions=True,
        )


def test_af4_trade_effects_use_same_fee_inclusive_average_cost_pnl() -> None:
    effects = replay_account_trade_effects(
        [
            {"id": 1, "ts_code": "000001.SZ", "side": "BUY", "quantity": 100, "price": 10, "fee": 1, "tax": 0},
            {"id": 2, "ts_code": "000001.SZ", "side": "SELL", "quantity": 40, "price": 12, "fee": 0.4, "tax": 0.4},
        ]
    )

    assert effects[0]["realized_pnl_delta"] == Decimal("0")
    assert effects[1]["avg_cost_before"] == Decimal("10.01")
    assert effects[1]["closed_quantity"] == Decimal("40")
    assert effects[1]["realized_pnl_delta"] == Decimal("78.80")


def test_af4_decision_journal_links_account_trade_with_replay_pnl(monkeypatch: pytest.MonkeyPatch) -> None:
    trades = [
        {
            "id": 1,
            "user_id": 7,
            "account_id": 11,
            "ts_code": "000001.SZ",
            "side": "BUY",
            "quantity": Decimal("100"),
            "price": Decimal("10"),
            "fee": Decimal("1"),
            "tax": Decimal("0"),
            "trade_date": "2026-01-01",
            "trade_time": None,
            "status": "ACTIVE",
        },
        {
            "id": 2,
            "user_id": 7,
            "account_id": 11,
            "ts_code": "000001.SZ",
            "side": "SELL",
            "quantity": Decimal("40"),
            "price": Decimal("12"),
            "fee": Decimal("0.4"),
            "tax": Decimal("0.4"),
            "trade_date": "2026-01-02",
            "trade_time": None,
            "status": "ACTIVE",
        },
    ]
    trades[0]["_is_plan_fill"] = False
    trades[1]["_is_plan_fill"] = True

    realized_pnl, realized_pnl_ratio = decision_journal_service._linked_fills_realized_pnl(trades)

    assert realized_pnl == Decimal("78.80")
    assert realized_pnl_ratio == Decimal("78.80") / (Decimal("10.01") * Decimal("40"))
