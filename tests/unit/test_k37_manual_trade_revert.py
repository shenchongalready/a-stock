"""K-37 manual account-trade soft-revert contract gates."""

from __future__ import annotations

import copy
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.api.account_workspace_routes as routes
import src.services.account.account_workspace_service as workspace
import src.services.account.trade_write as trade_write
from src.api.auth_dependencies import current_user


pytestmark = pytest.mark.unit


def _trade(**overrides: Any) -> dict[str, Any]:
    row = {
        "id": 31,
        "user_id": 7,
        "account_id": 3,
        "ts_code": "600000.SH",
        "stock_name": "浦发银行",
        "trade_date": date(2026, 7, 22),
        "trade_time": None,
        "side": "BUY",
        "price": Decimal("10"),
        "quantity": Decimal("100"),
        "amount": Decimal("1000"),
        "fee": Decimal("0"),
        "tax": Decimal("0"),
        "external_id": None,
        "created_at": datetime(2026, 7, 22, 9, tzinfo=UTC),
        "updated_at": datetime(2026, 7, 22, 9, tzinfo=UTC),
        "reason": "original",
        "plan": None,
        "market_context": None,
        "emotion_score": None,
        "confidence_score": None,
        "source": "MANUAL",
        "status": "ACTIVE",
        "import_batch_id": None,
        "trade_fingerprint": "internal-fingerprint",
    }
    row.update(overrides)
    return row


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    return TestClient(app)


class _Result:
    def __init__(self, *, row: Any = None, rows: list[Any] | None = None, rowcount: int = 0) -> None:
        self._row = row
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self) -> "_Result":
        return self

    def one_or_none(self) -> Any:
        return self._row

    def all(self) -> list[Any]:
        return self._rows


class _WriteSession:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        sql = " ".join(str(statement).split())
        self.calls.append((sql, params))
        if "UPDATE account_trades" in sql:
            return _Result(
                row={**_trade(), "status": "REVERTED", "reason": params["reason"]}
            )
        return _Result()


def test_trade_write_is_conditional_soft_revert_and_updates_timestamp() -> None:
    session = _WriteSession()
    row = trade_write.revert_manual_trade(
        session,
        trade_id=31,
        user_id=7,
        account_id=3,
        reason="wrong quantity",
    )
    sql, params = session.calls[0]
    assert "UPDATE account_trades" in sql
    assert "status = 'REVERTED'" in sql
    assert "updated_at = now()" in sql
    assert "AND status = 'ACTIVE'" in sql
    assert "import_batch_id IS NULL" in sql
    assert "source = 'MANUAL'" in sql
    assert params["reason"] == "wrong quantity"
    assert row is not None and row["status"] == "REVERTED"


def test_public_trade_projection_is_closed_non_mutating_and_keeps_zero() -> None:
    raw = _trade()
    before = copy.deepcopy(raw)
    public = workspace.project_account_trade(raw, account_name="主账户")
    assert raw == before
    assert set(public) == set(workspace._PUBLIC_TRADE_FIELDS)
    assert public["fee"] == 0
    assert public["tax"] == 0
    assert public["status"] == "ACTIVE"
    assert public["account_name"] == "主账户"
    serialized = repr(public)
    assert "trade_fingerprint" not in serialized
    assert "import_batch_id" not in serialized
    assert "user_id" not in serialized


def test_default_and_explicit_false_trade_list_are_byte_identical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    public = workspace.project_account_trade(_trade(), account_name="主账户")

    def fake_list(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        calls.append((args, kwargs))
        return [public]

    monkeypatch.setattr(workspace, "list_trades", fake_list)
    with _client() as client:
        default = client.get("/investment-accounts/trades?account_id=3")
        explicit = client.get(
            "/investment-accounts/trades?account_id=3&include_reverted=false"
        )
        included = client.get(
            "/investment-accounts/trades?account_id=3&include_reverted=true"
        )
    assert default.content == explicit.content
    assert calls[0] == ((7, 3), {})
    assert calls[1] == ((7, 3), {})
    assert calls[2] == ((7, 3), {"include_reverted": True})
    assert included.status_code == 200


def test_revert_route_projects_first_and_replay_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results = [
        {
            "trade": workspace.project_account_trade(
                _trade(status="REVERTED"),
                account_name="主账户",
            ),
            "reverted": True,
            "recalculation": {"trades_replayed": 0, "positions_active": 0},
        },
        {
            "trade": workspace.project_account_trade(
                _trade(status="REVERTED"),
                account_name="主账户",
            ),
            "reverted": False,
            "recalculation": None,
        },
    ]
    monkeypatch.setattr(workspace, "revert_manual_trade", lambda *_args, **_kwargs: results.pop(0))
    with _client() as client:
        first = client.post(
            "/investment-accounts/3/trades/31/revert",
            json={"reason": "  wrong quantity  "},
        )
        replay = client.post(
            "/investment-accounts/3/trades/31/revert",
            json={"reason": "again"},
        )
    assert first.status_code == replay.status_code == 200
    assert first.json()["data"]["reverted"] is True
    assert first.json()["data"]["recalculation"]["trades_replayed"] == 0
    assert replay.json()["data"] == {
        "trade": first.json()["data"]["trade"],
        "reverted": False,
        "recalculation": None,
    }


@pytest.mark.parametrize("reason", ["", "   ", "x" * 501])
def test_revert_reason_is_structured_422(
    reason: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        workspace,
        "revert_manual_trade",
        lambda *_args, **_kwargs: pytest.fail("invalid request must not enter service"),
    )
    with _client() as client:
        response = client.post(
            "/investment-accounts/3/trades/31/revert",
            json={"reason": reason},
        )
    assert response.status_code == 422


def test_imported_trade_is_fixed_409_and_nonowner_is_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with _client() as client:
        monkeypatch.setattr(
            workspace,
            "revert_manual_trade",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                workspace.ImportedTradeRequiresBatchRevert()
            ),
        )
        imported = client.post(
            "/investment-accounts/3/trades/31/revert",
            json={"reason": "wrong quantity"},
        )
        monkeypatch.setattr(
            workspace,
            "revert_manual_trade",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                LookupError("account trade not found")
            ),
        )
        missing = client.post(
            "/investment-accounts/3/trades/31/revert",
            json={"reason": "wrong quantity"},
        )
    assert imported.status_code == 409
    assert imported.json()["detail"]["code"] == "IMPORTED_TRADE_REQUIRES_BATCH_REVERT"
    assert missing.status_code == 404


class _ConcurrentStore:
    def __init__(self) -> None:
        self.trade = _trade()
        self.lock = threading.Lock()
        self.replays = 0


class _ConcurrentSession:
    def __init__(self, store: _ConcurrentStore) -> None:
        self.store = store
        self.locked = False

    def execute(self, statement: Any, _params: dict[str, Any]) -> _Result:
        sql = " ".join(str(statement).split())
        if "FROM account_trades" in sql and "FOR UPDATE" in sql:
            self.store.lock.acquire()
            self.locked = True
            return _Result(row=dict(self.store.trade))
        raise AssertionError(sql)


def _install_concurrent_store(
    monkeypatch: pytest.MonkeyPatch,
    store: _ConcurrentStore,
    *,
    fail_replay: bool = False,
) -> None:
    @contextmanager
    def fake_scope() -> Iterator[_ConcurrentSession]:
        session = _ConcurrentSession(store)
        snapshot = copy.deepcopy(store.trade)
        replay_count = store.replays
        try:
            yield session
        except BaseException:
            store.trade = snapshot
            store.replays = replay_count
            raise
        finally:
            if session.locked:
                store.lock.release()

    def owned(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"id": 3, "account_name": "主账户"}

    def write(
        _session: Any,
        *,
        reason: str,
        **_kwargs: Any,
    ) -> dict[str, Any] | None:
        if store.trade["status"] != "ACTIVE":
            return None
        store.trade = {
            **store.trade,
            "status": "REVERTED",
            "reason": reason,
            "updated_at": datetime(2026, 7, 23, 10, tzinfo=UTC),
        }
        return dict(store.trade)

    def replay(*_args: Any, **_kwargs: Any) -> dict[str, int]:
        store.replays += 1
        if fail_replay:
            raise RuntimeError("replay failed")
        return {"trades_replayed": 0, "positions_active": 0}

    monkeypatch.setattr(workspace, "session_scope", fake_scope)
    monkeypatch.setattr(workspace, "_owned_account", owned)
    monkeypatch.setattr(workspace, "write_revert_manual_trade", write)
    monkeypatch.setattr(workspace, "_recalculate_account", replay)


def test_two_concurrent_reverts_have_one_transition_and_one_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ConcurrentStore()
    _install_concurrent_store(monkeypatch, store)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda reason: workspace.revert_manual_trade(
                    7,
                    3,
                    31,
                    reason=reason,
                ),
                ["first", "second"],
            )
        )
    assert sorted(result["reverted"] for result in results) == [False, True]
    assert store.replays == 1
    assert store.trade["status"] == "REVERTED"


def test_replay_failure_rolls_back_trade_transition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ConcurrentStore()
    before = copy.deepcopy(store.trade)
    _install_concurrent_store(monkeypatch, store, fail_replay=True)
    with pytest.raises(RuntimeError, match="replay failed"):
        workspace.revert_manual_trade(7, 3, 31, reason="wrong quantity")
    assert store.trade == before
    assert store.replays == 0


def test_imported_and_nonmanual_fail_before_write_or_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for trade, expected in (
        (_trade(import_batch_id=99, source="IMPORT"), workspace.ImportedTradeRequiresBatchRevert),
        (_trade(source="SYSTEM"), workspace.ManualTradeRevertNotAllowed),
    ):
        store = _ConcurrentStore()
        store.trade = trade
        _install_concurrent_store(monkeypatch, store)
        with pytest.raises(expected):
            workspace.revert_manual_trade(7, 3, 31, reason="wrong quantity")
        assert store.replays == 0
        assert store.trade == trade


def test_openapi_declares_additive_trade_fields_and_closed_revert_result() -> None:
    with _client() as client:
        document = client.get("/openapi.json").json()
    schemas = document["components"]["schemas"]
    trade_schema = schemas["AccountTrade"]
    assert trade_schema["properties"]["status"]["enum"] == ["ACTIVE", "REVERTED"]
    assert "updated_at" in trade_schema["properties"]
    assert "trade_fingerprint" not in trade_schema["properties"]
    assert "import_batch_id" not in trade_schema["properties"]
    assert schemas["AccountTradeRevertResult"]["additionalProperties"] is False
    assert (
        "/investment-accounts/{account_id}/trades/{trade_id}/revert"
        in document["paths"]
    )
