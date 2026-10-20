from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from src.services.account import account_workspace_service as workspace
from src.services.ops import auth_service as auth


pytestmark = pytest.mark.unit


class _Result:
    def __init__(self, row: Any = None) -> None:
        self.row = row

    def mappings(self) -> _Result:
        return self

    def one_or_none(self) -> Any:
        return self.row

    def one(self) -> Any:
        if self.row is None:
            raise AssertionError("expected one row")
        return self.row

    def scalar_one_or_none(self) -> Any:
        return self.row


def _sql(statement: Any) -> str:
    return " ".join(str(statement).split())


def _auth_user(**overrides: Any) -> dict[str, Any]:
    row = {
        "id": 7,
        "username": "alice",
        "display_name": "Alice",
        "email": "alice@example.test",
        "role": "USER",
        "status": "ACTIVE",
        "password_hash": "hash:GoodPassword1",
        "failed_login_count": 0,
        "locked_until": None,
        "created_at": datetime(2026, 7, 19, tzinfo=UTC),
        "last_login_at": None,
    }
    row.update(overrides)
    return row


class _AuthStore:
    def __init__(self, user: dict[str, Any] | None = None) -> None:
        self.user = user or _auth_user()
        self.user_lock = threading.Lock()
        self.reset_lock = threading.Lock()
        self.reset_code = {
            "id": 91,
            "user_id": self.user["id"],
            "used_at": None,
            "revoked_at": None,
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
        self.sessions: list[dict[str, Any]] = [
            {"id": 50, "user_id": self.user["id"], "revoked_at": None, "revoked_reason": None}
        ]
        self.statements: list[str] = []
        self.statement_lock = threading.Lock()

    def record(self, sql: str) -> None:
        with self.statement_lock:
            self.statements.append(sql)


class _AuthSession:
    def __init__(self, store: _AuthStore) -> None:
        self.store = store
        self._user_lock_held = False
        self._reset_lock_held = False

    def close(self) -> None:
        if self._reset_lock_held:
            self.store.reset_lock.release()
            self._reset_lock_held = False
        if self._user_lock_held:
            self.store.user_lock.release()
            self._user_lock_held = False

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = _sql(statement)
        payload = params or {}
        self.store.record(sql)
        if sql.startswith("SELECT * FROM app_users"):
            assert "FOR UPDATE" in sql
            self.store.user_lock.acquire()
            self._user_lock_held = True
            return _Result(dict(self.store.user))
        if "SET failed_login_count = :failed_count" in sql:
            self.store.user["failed_login_count"] = payload["failed_count"]
            self.store.user["locked_until"] = payload["locked_until"]
            return _Result()
        if sql.startswith("INSERT INTO auth_sessions"):
            row = {
                "id": len(self.store.sessions) + 100,
                "user_id": payload["user_id"],
                "created_at": datetime.now(UTC),
                "idle_expires_at": payload["idle_expires_at"],
                "absolute_expires_at": payload["absolute_expires_at"],
                "revoked_at": None,
                "revoked_reason": None,
            }
            self.store.sessions.append(row)
            return _Result(row)
        if "SET last_login_at = now()" in sql:
            self.store.user["failed_login_count"] = 0
            self.store.user["locked_until"] = None
            self.store.user["last_login_at"] = datetime.now(UTC)
            return _Result(dict(self.store.user))
        if sql.startswith("SELECT * FROM password_reset_codes"):
            assert "FOR UPDATE" in sql
            self.store.reset_lock.acquire()
            self._reset_lock_held = True
            return _Result(dict(self.store.reset_code))
        if "SET password_hash = :password_hash" in sql:
            assert "failed_login_count = 0" in sql
            assert "locked_until = NULL" in sql
            self.store.user["password_hash"] = payload["password_hash"]
            self.store.user["failed_login_count"] = 0
            self.store.user["locked_until"] = None
            return _Result()
        if sql.startswith("UPDATE password_reset_codes SET used_at"):
            self.store.reset_code["used_at"] = datetime.now(UTC)
            return _Result()
        if "UPDATE auth_sessions" in sql and "password_reset" in sql:
            for session in self.store.sessions:
                if session["user_id"] == payload["user_id"] and session["revoked_at"] is None:
                    session["revoked_at"] = datetime.now(UTC)
                    session["revoked_reason"] = "password_reset"
            return _Result()
        raise AssertionError(f"unexpected auth SQL: {sql}")


def _install_auth_store(monkeypatch: pytest.MonkeyPatch, store: _AuthStore) -> None:
    @contextmanager
    def fake_session_scope() -> Iterator[_AuthSession]:
        session = _AuthSession(store)
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(auth, "session_scope", fake_session_scope)
    monkeypatch.setattr(auth, "audit_log", lambda **kwargs: None)
    monkeypatch.setattr(auth, "invalidate_auth_status_cache", lambda: None)
    monkeypatch.setattr(auth, "_verify_password", lambda password, encoded: encoded == f"hash:{password}")
    monkeypatch.setattr(auth, "_password_hash", lambda password: f"hash:{password}")


def test_login_locks_user_before_reading_and_keeps_success_writes_in_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AuthStore(_auth_user(failed_login_count=3, locked_until=None))
    _install_auth_store(monkeypatch, store)

    result = auth.login(username_or_email="alice", password="GoodPassword1")

    target_select = next(i for i, sql in enumerate(store.statements) if sql.startswith("SELECT * FROM app_users"))
    session_insert = next(i for i, sql in enumerate(store.statements) if sql.startswith("INSERT INTO auth_sessions"))
    user_reset = next(i for i, sql in enumerate(store.statements) if "SET last_login_at = now()" in sql)
    assert "FOR UPDATE" in store.statements[target_select]
    assert target_select < session_insert < user_reset
    assert store.user["failed_login_count"] == 0
    assert store.user["locked_until"] is None
    assert result["user"]["id"] == 7


def test_parallel_bad_passwords_do_not_lose_counts_and_threshold_blocks_correct_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AuthStore()
    _install_auth_store(monkeypatch, store)
    callers = auth.LOGIN_MAX_FAILED_ATTEMPTS
    start = threading.Barrier(callers)

    def fail_login(index: int) -> str:
        start.wait(timeout=5)
        with pytest.raises(ValueError, match="invalid username or password"):
            auth.login(username_or_email="alice", password=f"WrongPassword{index}")
        return "rejected"

    with ThreadPoolExecutor(max_workers=callers) as pool:
        assert list(pool.map(fail_login, range(callers))) == ["rejected"] * callers

    assert store.user["failed_login_count"] == callers
    assert store.user["locked_until"] is not None
    assert store.user["locked_until"] > datetime.now(UTC)
    with pytest.raises(PermissionError, match="temporarily locked"):
        auth.login(username_or_email="alice", password="GoodPassword1")
    assert store.user["failed_login_count"] == callers


def test_reset_password_clears_future_lock_consumes_code_and_revokes_old_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AuthStore(
        _auth_user(
            failed_login_count=auth.LOGIN_MAX_FAILED_ATTEMPTS,
            locked_until=datetime.now(UTC) + timedelta(minutes=10),
        )
    )
    _install_auth_store(monkeypatch, store)

    result = auth.reset_password(reset_code="rst_valid", new_password="NewPassword2")

    assert result == {"user_id": 7}
    assert store.user["password_hash"] == "hash:NewPassword2"
    assert store.user["failed_login_count"] == 0
    assert store.user["locked_until"] is None
    assert store.reset_code["used_at"] is not None
    assert store.sessions[0]["revoked_reason"] == "password_reset"
    with pytest.raises(ValueError, match="invalid username or password"):
        auth.login(username_or_email="alice", password="GoodPassword1")
    assert auth.login(username_or_email="alice", password="NewPassword2")["user"]["id"] == 7


def _trade_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "ts_code": "000001.SZ",
        "stock_name": "平安银行",
        "trade_date": date(2026, 7, 19),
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


class _TradeEntity:
    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row

    def to_dict(self) -> dict[str, Any]:
        return dict(self.row)


def _install_trade_basics(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        workspace,
        "get_settings",
        lambda: SimpleNamespace(account_trade_amount_tolerance_ratio=Decimal("0.005")),
    )
    monkeypatch.setattr(workspace, "_fingerprint", lambda user_id, account_id, payload: f"{user_id}:{account_id}:{payload.get('external_id')}")
    monkeypatch.setattr(workspace, "Trade", SimpleNamespace(from_row=lambda row: _TradeEntity(dict(row))))


def test_owned_account_lock_is_tenant_scoped_and_opt_in() -> None:
    class Session:
        def __init__(self) -> None:
            self.statements: list[tuple[str, dict[str, Any]]] = []

        def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
            self.statements.append((_sql(statement), params))
            return _Result({"id": 11, "user_id": 7})

    original_account = workspace.Account
    workspace.Account = SimpleNamespace(from_row=lambda row: _TradeEntity(dict(row)))
    try:
        locked = Session()
        workspace._owned_account(locked, user_id=7, account_id=11, for_update=True)
        unlocked = Session()
        workspace._owned_account(unlocked, user_id=7, account_id=11)
    finally:
        workspace.Account = original_account

    locked_sql, locked_params = locked.statements[0]
    assert "WHERE id = :account_id AND user_id = :user_id FOR UPDATE" in locked_sql
    assert locked_params == {"account_id": 11, "user_id": 7}
    assert "FOR UPDATE" not in unlocked.statements[0][0]
    assert "pg_advisory" not in locked_sql.lower()


@pytest.mark.parametrize(
    ("side", "expected"),
    [
        ("BUY", ["account", "insert", "replay"]),
        ("SELL", ["account", "position", "insert", "replay"]),
    ],
)
def test_create_trade_uses_fixed_lock_and_write_order(
    monkeypatch: pytest.MonkeyPatch,
    side: str,
    expected: list[str],
) -> None:
    _install_trade_basics(monkeypatch)
    events: list[str] = []
    session = object()

    @contextmanager
    def fake_session_scope() -> Iterator[object]:
        yield session

    def owned(candidate: object, **kwargs: Any) -> dict[str, Any]:
        assert candidate is session
        assert kwargs == {"user_id": 7, "account_id": 11, "for_update": True}
        events.append("account")
        return {"id": 11}

    def available(candidate: object, **kwargs: Any) -> Decimal:
        assert candidate is session
        events.append("position")
        return Decimal("20")

    def insert(candidate: object, **kwargs: Any) -> dict[str, Any]:
        assert candidate is session
        events.append("insert")
        return {"id": 1, **kwargs["values"]}

    def replay(candidate: object, **kwargs: Any) -> dict[str, int]:
        assert candidate is session
        events.append("replay")
        return {"trades_replayed": 1, "positions_active": 1}

    monkeypatch.setattr(workspace, "session_scope", fake_session_scope)
    monkeypatch.setattr(workspace, "_owned_account", owned)
    monkeypatch.setattr(workspace, "_available_quantity_for_update", available)
    monkeypatch.setattr(workspace, "insert_account_trade", insert)
    monkeypatch.setattr(workspace, "_recalculate_account", replay)

    workspace.create_trade(7, 11, _trade_payload(side=side, external_id=f"order-{side}"))

    assert events == expected


def test_missing_or_foreign_account_fails_before_position_or_insert(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_trade_basics(monkeypatch)
    writes = 0

    @contextmanager
    def fake_session_scope() -> Iterator[object]:
        yield object()

    def missing(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise LookupError("investment account not found")

    def forbidden(*args: Any, **kwargs: Any) -> Any:
        nonlocal writes
        writes += 1
        raise AssertionError("must fail before account-scoped writes")

    monkeypatch.setattr(workspace, "session_scope", fake_session_scope)
    monkeypatch.setattr(workspace, "_owned_account", missing)
    monkeypatch.setattr(workspace, "_available_quantity_for_update", forbidden)
    monkeypatch.setattr(workspace, "insert_account_trade", forbidden)

    with pytest.raises(LookupError, match="investment account not found"):
        workspace.create_trade(7, 99, _trade_payload(side="SELL"))
    assert writes == 0


class _TradeStore:
    def __init__(self) -> None:
        self.account_locks = {11: threading.Lock(), 12: threading.Lock()}
        self.trades: dict[int, list[dict[str, Any]]] = {11: [], 12: []}
        self.positions: dict[int, dict[str, dict[str, Any]]] = {11: {}, 12: {}}
        self.next_id = 1
        self.guard = threading.Lock()
        self.active_by_account = {11: 0, 12: 0}
        self.max_active_by_account = {11: 0, 12: 0}
        self.overlap_barrier: threading.Barrier | None = None


class _TradeSession:
    def __init__(self, store: _TradeStore) -> None:
        self.store = store
        self.locked_account: int | None = None


def _install_trade_store(monkeypatch: pytest.MonkeyPatch, store: _TradeStore) -> None:
    _install_trade_basics(monkeypatch)

    @contextmanager
    def fake_session_scope() -> Iterator[_TradeSession]:
        session = _TradeSession(store)
        snapshots = ({key: list(value) for key, value in store.trades.items()}, {key: dict(value) for key, value in store.positions.items()})
        try:
            yield session
        except Exception:
            with store.guard:
                store.trades = snapshots[0]
                store.positions = snapshots[1]
            raise
        finally:
            if session.locked_account is not None:
                account_id = session.locked_account
                with store.guard:
                    store.active_by_account[account_id] -= 1
                store.account_locks[account_id].release()

    def owned(session: _TradeSession, *, user_id: int, account_id: int, for_update: bool = False) -> dict[str, Any]:
        assert user_id == 7
        assert for_update is True
        store.account_locks[account_id].acquire()
        session.locked_account = account_id
        with store.guard:
            store.active_by_account[account_id] += 1
            store.max_active_by_account[account_id] = max(
                store.max_active_by_account[account_id], store.active_by_account[account_id]
            )
        return {"id": account_id, "user_id": user_id}

    def available(session: _TradeSession, *, account_id: int, ts_code: str, **kwargs: Any) -> Decimal:
        assert session.locked_account == account_id
        return Decimal(str(store.positions[account_id].get(ts_code, {}).get("quantity", 0)))

    def insert(session: _TradeSession, *, account_id: int, values: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        assert session.locked_account == account_id
        if store.overlap_barrier is not None:
            store.overlap_barrier.wait(timeout=5)
        with store.guard:
            row = {"id": store.next_id, "account_id": account_id, **values}
            store.next_id += 1
            store.trades[account_id].append(row)
            return row

    def recalculate(session: _TradeSession, *, account_id: int, **kwargs: Any) -> dict[str, int]:
        assert session.locked_account == account_id
        positions = workspace.replay_account_positions(list(store.trades[account_id]))
        store.positions[account_id] = {
            code: {**row, "available_quantity": row["quantity"]} for code, row in positions.items()
        }
        return {"trades_replayed": len(store.trades[account_id]), "positions_active": len(positions)}

    monkeypatch.setattr(workspace, "session_scope", fake_session_scope)
    monkeypatch.setattr(workspace, "_owned_account", owned)
    monkeypatch.setattr(workspace, "_available_quantity_for_update", available)
    monkeypatch.setattr(workspace, "insert_account_trade", insert)
    monkeypatch.setattr(workspace, "_recalculate_account", recalculate)


def _assert_saved_positions_equal_replay(store: _TradeStore, account_id: int) -> None:
    expected = workspace.replay_account_positions(store.trades[account_id])
    actual = store.positions[account_id]
    assert set(actual) == set(expected)
    for code, row in expected.items():
        for field in ("quantity", "cost", "realized_pnl"):
            assert actual[code][field] == row[field]
        assert actual[code]["available_quantity"] == row["quantity"]


def test_same_account_buy_buy_and_buy_sell_serialize_and_match_full_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _TradeStore()
    _install_trade_store(monkeypatch, store)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(
            pool.map(
                lambda payload: workspace.create_trade(7, 11, payload),
                [
                    _trade_payload(quantity=Decimal("10"), external_id="buy-1"),
                    _trade_payload(price=Decimal("12"), quantity=Decimal("5"), external_id="buy-2"),
                ],
            )
        )
    assert store.max_active_by_account[11] == 1
    _assert_saved_positions_equal_replay(store, 11)

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(
            pool.map(
                lambda payload: workspace.create_trade(7, 11, payload),
                [
                    _trade_payload(price=Decimal("11"), quantity=Decimal("3"), external_id="buy-3"),
                    _trade_payload(side="SELL", price=Decimal("13"), quantity=Decimal("8"), external_id="sell-1"),
                ],
            )
        )
    assert store.max_active_by_account[11] == 1
    _assert_saved_positions_equal_replay(store, 11)


def test_different_accounts_can_overlap_without_global_mutex(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _TradeStore()
    store.overlap_barrier = threading.Barrier(2)
    _install_trade_store(monkeypatch, store)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda item: workspace.create_trade(
                    7,
                    item,
                    _trade_payload(ts_code=f"00000{item}.SZ", external_id=f"account-{item}"),
                ),
                [11, 12],
            )
        )

    assert len(results) == 2
    assert len(store.trades[11]) == len(store.trades[12]) == 1
    _assert_saved_positions_equal_replay(store, 11)
    _assert_saved_positions_equal_replay(store, 12)


@pytest.mark.parametrize("failure_stage", ["insert", "replay"])
def test_insert_or_replay_failure_rolls_back_entire_trade_transaction(
    monkeypatch: pytest.MonkeyPatch,
    failure_stage: str,
) -> None:
    store = _TradeStore()
    _install_trade_store(monkeypatch, store)
    original_insert = workspace.insert_account_trade
    original_replay = workspace._recalculate_account

    if failure_stage == "insert":
        monkeypatch.setattr(workspace, "insert_account_trade", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("insert failed")))
    else:
        def fail_after_insert(*args: Any, **kwargs: Any) -> Any:
            original_replay(*args, **kwargs)
            raise RuntimeError("replay failed")

        monkeypatch.setattr(workspace, "_recalculate_account", fail_after_insert)

    with pytest.raises(RuntimeError, match=failure_stage):
        workspace.create_trade(7, 11, _trade_payload(external_id=f"fail-{failure_stage}"))

    assert store.trades[11] == []
    assert store.positions[11] == {}
    assert store.account_locks[11].acquire(blocking=False) is True
    store.account_locks[11].release()
    monkeypatch.setattr(workspace, "insert_account_trade", original_insert)
