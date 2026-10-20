"""K-38 account-list trustworthy valuation contract gates."""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

import src.api.account_workspace_routes as routes
import src.services.account.account_workspace_service as workspace
from src.api.auth_dependencies import current_user
from src.api.response_models import InvestmentAccountValuedRow
from src.infrastructure.responses import success_response


pytestmark = pytest.mark.unit


def _account(
    account_id: int = 1,
    *,
    position_count: int = 1,
    cash: Decimal = Decimal("100"),
    persisted_market_value: Decimal = Decimal("999"),
) -> dict[str, Any]:
    return {
        "id": account_id,
        "user_id": 7,
        "legacy_account_id": None,
        "broker_name": "测试券商",
        "account_name": f"账户{account_id}",
        "account_no_masked": None,
        "account_type": "SECURITIES",
        "currency": "CNY",
        "status": "ACTIVE",
        "metadata": {},
        "created_at": datetime(2026, 7, 1, tzinfo=UTC),
        "updated_at": datetime(2026, 7, 1, tzinfo=UTC),
        "position_count": position_count,
        "market_value": persisted_market_value,
        "cash_by_type": {"DEPOSIT": cash},
        "trade_cash_delta": Decimal("0"),
    }


def _quote(
    account_id: int,
    ts_code: str,
    *,
    quantity: Any,
    close: Any,
    trade_date: Any = date(2026, 7, 24),
    target: Any = date(2026, 7, 24),
) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "ts_code": ts_code,
        "quantity": quantity,
        "trade_date": trade_date,
        "close": close,
        "closed_trade_date": target,
    }


def _list(
    monkeypatch: pytest.MonkeyPatch,
    accounts: list[dict[str, Any]],
    valuation_rows: list[dict[str, Any]] | BaseException,
) -> tuple[list[dict[str, Any]], list[tuple[str, dict[str, Any]]]]:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((" ".join(str(sql).split()), copy.deepcopy(params)))
        if len(calls) == 1:
            return copy.deepcopy(accounts)
        if isinstance(valuation_rows, BaseException):
            raise valuation_rows
        return copy.deepcopy(valuation_rows)

    monkeypatch.setattr(workspace, "fetch_all", fake_fetch)
    monkeypatch.setattr(
        workspace,
        "_valuation_quote_bound",
        lambda: date(2026, 7, 24),
    )
    return workspace.list_accounts_with_valuation(7), calls


def _without_valuation(row: dict[str, Any]) -> dict[str, Any]:
    projected = copy.deepcopy(row)
    projected.pop("valuation")
    return projected


def test_full_fresh_uses_latest_bounded_prices_and_preserves_legacy_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _account(
        position_count=2,
        cash=Decimal("100"),
        persisted_market_value=Decimal("999"),
    )
    rows, calls = _list(
        monkeypatch,
        [raw],
        [
            _quote(1, "000001.SZ", quantity=Decimal("100"), close=Decimal("10")),
            _quote(1, "600000.SH", quantity=Decimal("50"), close=Decimal("20")),
        ],
    )

    row = rows[0]
    assert row["market_value"] == Decimal("999")
    assert row["valuation"] == {
        "market_value": Decimal("2000"),
        "total_assets": Decimal("2100"),
        "as_of": "2026-07-24T15:00:00+08:00",
        "freshness": "fresh",
        "coverage": 1.0,
        "status": "complete",
        "basis": "latest_bounded_quote",
    }
    assert _without_valuation(row) == {
        **{key: value for key, value in raw.items() if key != "cash_by_type"},
        "manual_cash_balance": Decimal("100"),
        "cash_balance": Decimal("100"),
    }
    assert len(calls) == 2


def test_full_stale_keeps_complete_values_and_oldest_fact_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, _calls = _list(
        monkeypatch,
        [_account(position_count=2)],
        [
            _quote(
                1,
                "000001.SZ",
                quantity=Decimal("10"),
                close=Decimal("8"),
                trade_date=date(2026, 7, 23),
            ),
            _quote(1, "600000.SH", quantity=Decimal("5"), close=Decimal("4")),
        ],
    )
    valuation = rows[0]["valuation"]
    assert valuation["market_value"] == Decimal("100")
    assert valuation["total_assets"] == Decimal("200")
    assert valuation["status"] == "complete"
    assert valuation["freshness"] == "stale"
    assert valuation["as_of"] == "2026-07-23T15:00:00+08:00"


@pytest.mark.parametrize(
    ("age_days", "expected_status", "expected_freshness"),
    [
        (0, "complete", "fresh"),
        (1, "complete", "stale"),
        (31, "complete", "stale"),
        (32, "unavailable", "unknown"),
    ],
)
def test_quote_age_boundary_is_honest(
    monkeypatch: pytest.MonkeyPatch,
    age_days: int,
    expected_status: str,
    expected_freshness: str,
) -> None:
    target = date(2026, 7, 24)
    rows, calls = _list(
        monkeypatch,
        [_account(cash=Decimal("0"))],
        [
            _quote(
                1,
                "000001.SZ",
                quantity=Decimal("2"),
                close=Decimal("10"),
                trade_date=target - timedelta(days=age_days),
                target=target,
            )
        ],
    )

    valuation = rows[0]["valuation"]
    assert calls[1][1]["quote_start"] == date(2026, 6, 23)
    assert valuation["status"] == expected_status
    assert valuation["freshness"] == expected_freshness
    if expected_status == "complete":
        assert valuation["market_value"] == Decimal("20")
        assert valuation["total_assets"] == Decimal("20")
        assert valuation["coverage"] == 1.0
    else:
        assert valuation["market_value"] is None
        assert valuation["total_assets"] is None
        assert valuation["coverage"] == 0.0
        assert valuation["as_of"] is None


def test_complete_with_zero_cash_keeps_zero_and_missing_target_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, _calls = _list(
        monkeypatch,
        [_account(cash=Decimal("0"))],
        [
            _quote(
                1,
                "000001.SZ",
                quantity=Decimal("2"),
                close=Decimal("10"),
                target=None,
            )
        ],
    )
    valuation = rows[0]["valuation"]
    assert rows[0]["cash_balance"] == Decimal("0")
    assert valuation["market_value"] == Decimal("20")
    assert valuation["total_assets"] == Decimal("20")
    assert valuation["coverage"] == 1.0
    assert valuation["status"] == "complete"
    assert valuation["freshness"] == "unknown"
    assert valuation["as_of"] == "2026-07-24T15:00:00+08:00"


def test_partial_never_returns_partial_sum(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, _calls = _list(
        monkeypatch,
        [_account(position_count=2)],
        [
            _quote(1, "000001.SZ", quantity=Decimal("10"), close=Decimal("8")),
            _quote(1, "600000.SH", quantity=Decimal("5"), close=None),
        ],
    )
    valuation = rows[0]["valuation"]
    assert valuation == {
        "market_value": None,
        "total_assets": None,
        "as_of": "2026-07-24T15:00:00+08:00",
        "freshness": "fresh",
        "coverage": 0.5,
        "status": "partial",
        "basis": "latest_bounded_quote",
    }


@pytest.mark.parametrize(
    "invalid_price",
    [
        None,
        0,
        Decimal("-0.01"),
        float("nan"),
        float("inf"),
        float("-inf"),
        Decimal("NaN"),
        Decimal("Infinity"),
    ],
)
def test_invalid_quote_is_unavailable_and_never_falls_back(
    monkeypatch: pytest.MonkeyPatch,
    invalid_price: Any,
) -> None:
    rows, _calls = _list(
        monkeypatch,
        [_account(persisted_market_value=Decimal("888"))],
        [_quote(1, "000001.SZ", quantity=Decimal("10"), close=invalid_price)],
    )
    assert rows[0]["market_value"] == Decimal("888")
    assert rows[0]["valuation"] == {
        "market_value": None,
        "total_assets": None,
        "as_of": None,
        "freshness": "unknown",
        "coverage": 0.0,
        "status": "unavailable",
        "basis": "latest_bounded_quote",
    }


def test_empty_holding_keeps_legal_zero_cash_and_skips_quote_sql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows, calls = _list(
        monkeypatch,
        [_account(position_count=0, cash=Decimal("0"), persisted_market_value=Decimal("0"))],
        AssertionError("valuation query must not run"),
    )
    assert len(calls) == 1
    assert rows[0]["valuation"] == {
        "market_value": Decimal("0"),
        "total_assets": Decimal("0"),
        "as_of": None,
        "freshness": "unknown",
        "coverage": 1.0,
        "status": "complete",
        "basis": "latest_bounded_quote",
    }


def test_mixed_accounts_are_isolated_and_query_failure_is_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = [
        _account(1, position_count=1, cash=Decimal("10")),
        _account(2, position_count=2, cash=Decimal("20")),
        _account(3, position_count=0, cash=Decimal("0")),
    ]
    rows, calls = _list(
        monkeypatch,
        accounts,
        [
            _quote(1, "000001.SZ", quantity=Decimal("1"), close=Decimal("10")),
            _quote(2, "600000.SH", quantity=Decimal("2"), close=Decimal("20")),
            _quote(2, "300001.SZ", quantity=Decimal("3"), close=None),
            _quote(999, "LEAK.SH", quantity=Decimal("1"), close=Decimal("999")),
        ],
    )
    by_id = {row["id"]: row["valuation"] for row in rows}
    assert by_id[1]["status"] == "complete"
    assert by_id[2]["status"] == "partial"
    assert by_id[2]["market_value"] is None
    assert by_id[3]["status"] == "complete"
    assert calls[1][1] == {
        "user_id": 7,
        "account_ids": [1, 2],
        "quote_start": date(2026, 6, 23),
        "quote_bound": date(2026, 7, 24),
    }

    failed, failed_calls = _list(
        monkeypatch,
        accounts,
        RuntimeError("SELECT password FROM secret_table"),
    )
    failed_by_id = {row["id"]: row["valuation"] for row in failed}
    assert len(failed_calls) == 2
    assert failed_by_id[1]["status"] == "unavailable"
    assert failed_by_id[2]["status"] == "unavailable"
    assert failed_by_id[3]["status"] == "complete"


def test_valuation_sql_is_owner_first_bounded_and_constant_for_1_10_100_accounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for count in (1, 10, 100):
        accounts = [_account(account_id, position_count=1) for account_id in range(1, count + 1)]
        valuation_rows = [
            _quote(
                account_id,
                f"{account_id:06d}.SZ",
                quantity=Decimal("1"),
                close=Decimal("10"),
            )
            for account_id in range(1, count + 1)
        ]
        rows, calls = _list(monkeypatch, accounts, valuation_rows)
        assert len(rows) == count
        assert len(calls) == 2
        sql = calls[1][0]
        assert "WITH user_accounts AS MATERIALIZED" in sql
        assert "owned_positions AS MATERIALIZED" in sql
        assert "JOIN user_accounts a ON a.id = p.account_id" in sql
        assert "p.user_id = :user_id" in sql
        assert "requested_codes AS MATERIALIZED" in sql
        assert "SELECT DISTINCT ts_code" in sql
        assert "daily.trade_date >= :quote_start" in sql
        assert "daily.trade_date <= target.closed_trade_date" in sql
        assert sql.index("daily.trade_date >= :quote_start") < sql.index(
            "ORDER BY daily.trade_date DESC LIMIT 1"
        )
        assert sql.index("daily.trade_date <= target.closed_trade_date") < sql.index(
            "ORDER BY daily.trade_date DESC LIMIT 1"
        )
        assert "daily.trade_date <= COALESCE" not in sql
        assert "CURRENT_DATE" not in sql
        assert "NOW()" not in sql.upper()
        assert "ORDER BY daily.trade_date DESC LIMIT 1" in sql
        assert "ts_daily_quotes" in sql
        assert "fetch_realtime_quotes" not in sql
        assert calls[1][1]["quote_start"] == date(2026, 6, 23)
        assert isinstance(calls[1][1]["quote_start"], date)


def test_multiple_accounts_share_one_requested_code_without_n_plus_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    accounts = [
        _account(1, position_count=1, cash=Decimal("0")),
        _account(2, position_count=1, cash=Decimal("0")),
    ]
    valuation_rows = [
        _quote(
            1,
            "000001.SZ",
            quantity=Decimal("1"),
            close=Decimal("10"),
        ),
        _quote(
            2,
            "000001.SZ",
            quantity=Decimal("2"),
            close=Decimal("10"),
        ),
    ]
    calls: list[tuple[str, dict[str, Any]]] = []
    clock_calls: list[None] = []

    def fake_fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((" ".join(str(sql).split()), copy.deepcopy(params)))
        return copy.deepcopy(accounts if len(calls) == 1 else valuation_rows)

    def fake_quote_bound() -> date:
        clock_calls.append(None)
        return date(2026, 7, 24)

    monkeypatch.setattr(workspace, "fetch_all", fake_fetch)
    monkeypatch.setattr(workspace, "_valuation_quote_bound", fake_quote_bound)

    rows = workspace.list_accounts_with_valuation(7)

    assert len(clock_calls) == 1
    assert len(calls) == 2
    assert calls[1][1]["account_ids"] == [1, 2]
    assert calls[1][1]["quote_start"] == date(2026, 6, 23)
    assert "SELECT DISTINCT ts_code" in calls[1][0]
    by_id = {int(row["id"]): row["valuation"] for row in rows}
    assert by_id[1]["market_value"] == Decimal("10")
    assert by_id[2]["market_value"] == Decimal("20")
    assert by_id[1]["status"] == by_id[2]["status"] == "complete"


def test_shanghai_closed_quote_bound_is_process_timezone_independent() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    script = (
        "from datetime import datetime, timezone;"
        "from src.services.account.account_workspace_service import _valuation_quote_bound;"
        "print(_valuation_quote_bound(now_utc=datetime(2026,7,24,6,59,tzinfo=timezone.utc)))"
    )
    outputs = []
    for zone in ("UTC", "Asia/Shanghai", "Pacific/Honolulu", "Asia/Tokyo"):
        env = {**os.environ, "TZ": zone}
        outputs.append(
            subprocess.check_output(
                [sys.executable, "-c", script],
                cwd=repo_root,
                env=env,
                text=True,
            ).strip()
        )
    assert outputs == ["2026-07-23"] * 4
    assert workspace._valuation_quote_bound(
        now_utc=datetime(2026, 7, 24, 7, 0, tzinfo=UTC),
    ) == date(2026, 7, 24)


def test_http_envelope_order_and_old_fields_are_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _account(
        position_count=1,
        cash=Decimal("17"),
        persisted_market_value=Decimal("91"),
    )
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((" ".join(str(sql).split()), copy.deepcopy(params)))
        if len(calls) == 1:
            return [copy.deepcopy(raw)]
        return [
            _quote(
                1,
                "000001.SZ",
                quantity=Decimal("3"),
                close=Decimal("11"),
            )
        ]

    monkeypatch.setattr(workspace, "fetch_all", fake_fetch)
    monkeypatch.setattr(
        workspace,
        "_valuation_quote_bound",
        lambda: date(2026, 7, 24),
    )
    real_list = workspace.list_accounts_with_valuation
    captured_rows: list[dict[str, Any]] = []

    def capture_real_list(user_id: int) -> list[dict[str, Any]]:
        rows = real_list(user_id)
        captured_rows.extend(copy.deepcopy(rows))
        return rows

    monkeypatch.setattr(
        routes.service,
        "list_accounts_with_valuation",
        capture_real_list,
    )
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)

    response = TestClient(app).get("/investment-accounts")

    assert response.status_code == 200
    assert len(calls) == 2
    payload = response.json()
    assert payload["success"] is True
    assert [row["id"] for row in payload["data"]] == [1]
    assert len(captured_rows) == 1
    validated = InvestmentAccountValuedRow.model_validate(captured_rows[0])
    assert validated.user_id == 7
    assert validated.metadata == {}
    assert validated.trade_cash_delta == 0
    assert validated.manual_cash_balance == 17
    assert validated.valuation.market_value == 33

    actual_without_valuation = json.loads(response.content)
    actual_without_valuation["data"][0].pop("valuation")
    legacy_row = {
        key: value
        for key, value in raw.items()
        if key != "cash_by_type"
    }
    legacy_row["manual_cash_balance"] = Decimal("17")
    legacy_row["cash_balance"] = Decimal("17")
    expected_legacy_bytes = JSONResponse(
        jsonable_encoder(success_response([legacy_row]))
    ).body
    assert JSONResponse(actual_without_valuation).body == expected_legacy_bytes
    assert list(actual_without_valuation["data"][0]) == list(
        jsonable_encoder(legacy_row)
    )


def test_create_response_and_openapi_keep_legacy_account_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = {
        "id": 9,
        "legacy_account_id": None,
        "broker_name": "A",
        "account_name": "新账户",
        "account_no_masked": None,
        "account_type": "SECURITIES",
        "currency": "CNY",
        "status": "ACTIVE",
        "position_count": 0,
        "market_value": Decimal("0"),
        "cash_balance": Decimal("0"),
    }
    calls: list[tuple[int, dict[str, Any]]] = []

    def fake_create(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        calls.append((user_id, copy.deepcopy(payload)))
        return copy.deepcopy(created)

    monkeypatch.setattr(routes.service, "create_account", fake_create)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)

    response = TestClient(app).post(
        "/investment-accounts",
        json={"broker_name": "A", "account_name": "新账户"},
    )

    assert response.status_code == 200
    assert response.content == JSONResponse(
        jsonable_encoder(
            success_response(copy.deepcopy(created), "investment account created")
        )
    ).body
    assert calls == [
        (
            7,
            {
                "broker_name": "A",
                "account_name": "新账户",
                "account_no_masked": None,
                "account_type": "SECURITIES",
                "currency": "CNY",
                "metadata": "{}",
            },
        )
    ]

    schema = app.openapi()
    post_schema = schema["paths"]["/investment-accounts"]["post"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    assert post_schema["$ref"].endswith("/ApiEnvelope_InvestmentAccount_")
    legacy_schema = schema["components"]["schemas"]["InvestmentAccount"]
    assert "valuation" not in legacy_schema["properties"]
    assert "additionalProperties" not in legacy_schema


def test_overview_nonempty_runtime_openapi_and_sql_keep_legacy_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sql_calls: list[tuple[str, dict[str, Any]]] = []

    def fake_fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        sql_calls.append((" ".join(str(sql).split()), copy.deepcopy(params)))
        return [_account(position_count=1, cash=Decimal("25"))]

    position = {
        "id": 3,
        "account_id": 1,
        "account_name": "账户1",
        "ts_code": "000001.SZ",
        "stock_name": "平安银行",
        "quantity": Decimal("2"),
        "avg_cost": Decimal("8"),
        "latest_price": Decimal("10"),
        "market_value": Decimal("20"),
        "floating_pnl": Decimal("4"),
        "floating_pnl_ratio": Decimal("0.25"),
        "source_accounts": None,
        "price_source": "stored",
        "quote_time": None,
    }
    monkeypatch.setattr(workspace, "fetch_all", fake_fetch)
    monkeypatch.setattr(
        workspace,
        "_account_valuation_rows",
        lambda *_args, **_kwargs: pytest.fail("overview must not query valuation"),
    )
    monkeypatch.setattr(
        workspace,
        "list_positions",
        lambda user_id, account_id=None, realtime=True: [copy.deepcopy(position)],
    )
    monkeypatch.setattr(
        workspace,
        "latest_daily_quote_by_codes",
        lambda codes: {"000001.SZ": {"pre_close": Decimal("9")}},
    )

    overview = workspace.account_overview(7, realtime=False)

    assert len(sql_calls) == 1
    assert sql_calls[0][1] == {"user_id": 7}
    assert "valuation" not in overview["accounts"][0]
    assert overview["position_count"] == 1
    assert overview["market_value"] == Decimal("20")
    assert overview["total_assets"] == Decimal("45")

    monkeypatch.setattr(
        routes.service,
        "account_overview",
        lambda user_id, account_id=None, realtime=True: copy.deepcopy(overview),
    )
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    response = TestClient(app).get(
        "/investment-accounts/overview",
        params={"realtime": "false"},
    )

    assert response.status_code == 200
    assert response.content == JSONResponse(
        jsonable_encoder(success_response(copy.deepcopy(overview)))
    ).body
    assert "valuation" not in response.json()["data"]["accounts"][0]
    schema = app.openapi()
    overview_schema = schema["paths"]["/investment-accounts/overview"]["get"][
        "responses"
    ]["200"]["content"]["application/json"]["schema"]
    assert overview_schema["$ref"].endswith("/ApiEnvelope_AccountOverview_")
    account_items = schema["components"]["schemas"]["AccountOverview"]["properties"][
        "accounts"
    ]["items"]
    assert account_items["$ref"].endswith("/InvestmentAccount")


def test_openapi_closes_account_and_valuation_schemas() -> None:
    app = FastAPI()
    app.include_router(routes.router)
    schemas = app.openapi()["components"]["schemas"]
    account_schema = schemas["InvestmentAccountValuedRow"]
    valuation_schema = schemas["AccountValuation"]

    assert account_schema["additionalProperties"] is False
    assert valuation_schema["additionalProperties"] is False
    assert set(account_schema["properties"]) == {
        "id",
        "legacy_account_id",
        "broker_name",
        "account_name",
        "account_no_masked",
        "account_type",
        "currency",
        "status",
        "position_count",
        "market_value",
        "cash_balance",
        "user_id",
        "metadata",
        "created_at",
        "updated_at",
        "manual_cash_balance",
        "trade_cash_delta",
        "valuation",
    }
    assert set(account_schema["required"]) == set(account_schema["properties"])
    assert account_schema["properties"]["valuation"]["$ref"].endswith("/AccountValuation")
    assert "valuation" in account_schema["required"]
    assert set(valuation_schema["properties"]) == {
        "market_value",
        "total_assets",
        "as_of",
        "freshness",
        "coverage",
        "status",
        "basis",
    }
    assert set(valuation_schema["required"]) == set(valuation_schema["properties"])
    assert valuation_schema["properties"]["freshness"]["enum"] == [
        "fresh",
        "stale",
        "unknown",
    ]
    assert valuation_schema["properties"]["status"]["enum"] == [
        "complete",
        "partial",
        "unavailable",
    ]
    assert valuation_schema["properties"]["basis"]["const"] == "latest_bounded_quote"
    assert valuation_schema["properties"]["coverage"]["minimum"] == 0
    assert valuation_schema["properties"]["coverage"]["maximum"] == 1
    as_of_schema = valuation_schema["properties"]["as_of"]
    assert any(part.get("format") == "date-time" for part in as_of_schema["anyOf"])

    paths = app.openapi()["paths"]
    list_schema = paths["/investment-accounts"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    assert list_schema["$ref"].endswith(
        "/ApiEnvelope_list_InvestmentAccountValuedRow__"
    )
