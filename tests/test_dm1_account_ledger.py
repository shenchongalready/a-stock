"""DOMAIN-MODEL-001 DM-1/DM-2 · account-ledger typed entities + repo facade.

Pure unit tests (no DB): exercise the from_row/to_dict boundary, prove the
facade dict shape matches the legacy ``dict(row)`` contract, and guard the
column sets against schema drift.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import date, datetime, time
from decimal import Decimal

import pytest

from src.domain.account_ledger import Account, CashFlow, Position, Trade
from src.repositories import account_ledger_repository

pytestmark = pytest.mark.unit


# --- representative DB rows (column -> DB-native typed value) ---------------

ACCOUNT_ROW = {
    "id": 1,
    "legacy_account_id": None,
    "user_id": 7,
    "broker_name": "华泰证券",
    "account_name": "主账户",
    "account_no_masked": "****1234",
    "currency": "CNY",
    "status": "ACTIVE",
    "created_at": datetime(2026, 6, 1, 9, 30, 0),
    "updated_at": datetime(2026, 6, 20, 15, 0, 0),
    "account_type": "SECURITIES",
    "metadata": {"risk": "balanced"},
}

POSITION_ROW = {
    "id": 11,
    "user_id": 7,
    "account_id": 1,
    "ts_code": "600519.SH",
    "stock_name": "贵州茅台",
    "quantity": Decimal("100"),
    "available_quantity": Decimal("100"),
    "avg_cost": Decimal("1680.5000"),
    "latest_price": None,
    "market_value": None,
    "status": "ACTIVE",
    "created_at": datetime(2026, 6, 1, 9, 30, 0),
    "updated_at": datetime(2026, 6, 20, 15, 0, 0),
    "floating_pnl": None,
    "target_price": Decimal("2000.0000"),
    "stop_loss_price": Decimal("1500.0000"),
    "strategy_tags": None,
    "watch_conditions": None,
    "realized_pnl": Decimal("0"),
}

TRADE_ROW = {
    "id": 21,
    "user_id": 7,
    "account_id": 1,
    "ts_code": "600519.SH",
    "stock_name": "贵州茅台",
    "trade_date": date(2026, 6, 18),
    "trade_time": time(10, 15, 30),
    "side": "BUY",
    "price": Decimal("1680.5000"),
    "quantity": Decimal("100"),
    "amount": Decimal("168050.0000"),
    "fee": Decimal("50.4150"),
    "tax": Decimal("0"),
    "external_id": None,
    "created_at": datetime(2026, 6, 18, 10, 15, 30),
    "updated_at": datetime(2026, 6, 18, 10, 15, 30),
    "reason": "建仓",
    "plan": None,
    "market_context": None,
    "emotion_score": 3,
    "confidence_score": 4,
    "source": "MANUAL",
    "status": "ACTIVE",
    "import_batch_id": None,
    "trade_fingerprint": "abc123",
}

CASH_FLOW_ROW = {
    "id": 31,
    "user_id": 7,
    "account_id": 1,
    "flow_type": "DEPOSIT",
    "flow_date": date(2026, 6, 1),
    "amount": Decimal("200000.0000"),
    "currency": "CNY",
    "ts_code": None,
    "note": "入金",
    "created_at": datetime(2026, 6, 1, 9, 0, 0),
    "updated_at": datetime(2026, 6, 1, 9, 0, 0),
    "source": "MANUAL",
    "status": "ACTIVE",
}

CASES = [
    (Account, ACCOUNT_ROW),
    (Position, POSITION_ROW),
    (Trade, TRADE_ROW),
    (CashFlow, CASH_FLOW_ROW),
]


# --- DM-1: entity boundary -------------------------------------------------

@pytest.mark.parametrize("entity_cls, row", CASES)
def test_from_row_to_dict_round_trips_table_columns(entity_cls, row) -> None:
    expected = {column: row[column] for column in entity_cls._COLUMNS}
    assert entity_cls.from_row(row).to_dict() == expected


@pytest.mark.parametrize("entity_cls, row", CASES)
def test_from_row_ignores_enriched_keys(entity_cls, row) -> None:
    # SELECT t.*, a.account_name, <computed...> rows carry extra keys; the entity
    # parses only its own columns and drops the rest.
    enriched = {**row, "account_name": "主账户", "display_stock_name": "x", "concept_count": 9}
    assert entity_cls.from_row(enriched).to_dict() == entity_cls.from_row(row).to_dict()


@pytest.mark.parametrize("entity_cls, row", CASES)
def test_to_dict_preserves_db_native_value_types(entity_cls, row) -> None:
    result = entity_cls.from_row(row).to_dict()
    for column, value in row.items():
        if value is not None:
            assert type(result[column]) is type(value), column


def test_decimal_and_date_are_not_coerced() -> None:
    out = Trade.from_row(TRADE_ROW).to_dict()
    assert isinstance(out["price"], Decimal) and out["price"] == Decimal("1680.5000")
    assert isinstance(out["trade_date"], date) and out["trade_date"] == date(2026, 6, 18)
    assert isinstance(out["trade_time"], time)
    assert isinstance(Account.from_row(ACCOUNT_ROW).to_dict()["metadata"], dict)


@pytest.mark.parametrize(
    "entity_cls, expected_columns",
    [
        (Account, {"id", "legacy_account_id", "user_id", "broker_name", "account_name",
                   "account_no_masked", "currency", "status", "created_at", "updated_at",
                   "account_type", "metadata"}),
        (Position, {"id", "user_id", "account_id", "ts_code", "stock_name", "quantity",
                    "available_quantity", "avg_cost", "latest_price", "market_value", "status",
                    "created_at", "updated_at", "floating_pnl", "target_price", "stop_loss_price",
                    "strategy_tags", "watch_conditions", "realized_pnl"}),
        (Trade, {"id", "user_id", "account_id", "ts_code", "stock_name", "trade_date", "trade_time",
                 "side", "price", "quantity", "amount", "fee", "tax", "external_id", "created_at",
                 "updated_at", "reason", "plan", "market_context", "emotion_score",
                 "confidence_score", "source", "status", "import_batch_id", "trade_fingerprint"}),
        (CashFlow, {"id", "user_id", "account_id", "flow_type", "flow_date", "amount", "currency",
                    "ts_code", "note", "created_at", "updated_at", "source", "status"}),
    ],
)
def test_columns_match_documented_schema(entity_cls, expected_columns) -> None:
    # Drift guard: entity columns must equal the live table columns documented here.
    assert set(entity_cls._COLUMNS) == expected_columns
    assert tuple(f.name for f in fields(entity_cls)) == entity_cls._COLUMNS


# --- DM-2: facade shape == legacy dict(row) --------------------------------

def test_list_trades_facade_matches_legacy_join_row() -> None:
    # account_workspace_service.list_trades emitted dict(row) of "SELECT t.*, a.account_name".
    legacy_row = {**TRADE_ROW, "account_name": "主账户"}
    facade = {**Trade.from_row(legacy_row).to_dict(), "account_name": legacy_row["account_name"]}
    assert facade == legacy_row


def test_list_cash_flows_facade_matches_legacy_join_row() -> None:
    legacy_row = {**CASH_FLOW_ROW, "account_name": "主账户"}
    facade = {**CashFlow.from_row(legacy_row).to_dict(), "account_name": legacy_row["account_name"]}
    assert facade == legacy_row


def test_repo_typed_reads_and_dict_facade(monkeypatch) -> None:
    # account_ledger_repository owns investment_accounts reads only; position/trade/cash-flow
    # reads moved to account_workspace_service (the dead repo list_* facades were removed in PA-5-2).
    monkeypatch.setattr(account_ledger_repository, "fetch_one", lambda sql, params=None: dict(ACCOUNT_ROW))

    account = account_ledger_repository.fetch_account(7, 1)
    assert isinstance(account, Account)
    assert account_ledger_repository.fetch_account_as_dict(7, 1) == Account.from_row(ACCOUNT_ROW).to_dict()


def test_repo_fetch_account_returns_none_when_absent(monkeypatch) -> None:
    monkeypatch.setattr(account_ledger_repository, "fetch_one", lambda sql, params=None: None)
    assert account_ledger_repository.fetch_account(7, 999) is None
    assert account_ledger_repository.fetch_account_as_dict(7, 999) is None


# --- DM-1 finish: list_positions hot-path row builder ----------------------

def test_position_row_builder_equals_legacy_dict_row() -> None:
    # list_positions emits dict(row) of "SELECT p.*, <enrichment...>". The typed
    # builder must reproduce it byte-for-byte: Position base columns via the entity,
    # enrichment keys re-attached unchanged.
    from src.services.account.account_workspace_service import _position_row

    enriched_row = {
        **POSITION_ROW,
        "account_name": "主账户",
        "display_stock_name": "贵州茅台",
        "industry": "白酒",
        "sw_industry_l1": "食品饮料",
        "sw_industry_l2": "白酒",
        "sw_industry_l3": "白酒",
        "concept_count": 3,
        "concepts": [{"name": "白酒"}],
        "leadership": {"is_leader": True},
        "is_leader": True,
        "leader_concepts": ["白酒"],
    }
    built = _position_row(enriched_row)
    assert built == dict(enriched_row)  # key-set + values identical
    # base columns are exactly the Position table columns; enrichment fully preserved
    assert set(built) - set(Position._COLUMNS) == {
        "account_name", "display_stock_name", "industry", "sw_industry_l1", "sw_industry_l2",
        "sw_industry_l3", "concept_count", "concepts", "leadership", "is_leader", "leader_concepts",
    }
