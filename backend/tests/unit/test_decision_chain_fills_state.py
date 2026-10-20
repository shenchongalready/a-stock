"""DECISION-CHAIN-FILLS-STATE: K-23 state, fill ledger, review and migration gates."""
from __future__ import annotations

import copy
import importlib.util
import inspect
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

import pytest

from src.api.decision_journal_routes import TradePlanCreate
from src.api.response_models import TradePlan
from src.services import action_queue_producers as producers
from src.services import trade_plan_review_service as reviews
from src.services.ops import decision_journal_service as journal


pytestmark = pytest.mark.unit


class _Result:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []

    def mappings(self) -> "_Result":
        return self

    def one_or_none(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None

    def one(self) -> dict[str, Any]:
        assert len(self.rows) == 1
        return self.rows[0]

    def all(self) -> list[dict[str, Any]]:
        return self.rows


class _UpdateSession:
    def __init__(self, current: dict[str, Any]) -> None:
        self.current = current
        self.sql: list[str] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.sql.append(sql)
        if "SELECT * FROM trade_plans" in sql:
            return _Result([dict(self.current)])
        if "UPDATE trade_plans" in sql:
            updated = dict(self.current)
            updated["status"] = (params or {}).get("value_0")
            self.current = updated
            return _Result([dict(updated)])
        raise AssertionError(sql)


@pytest.mark.parametrize(
    "source,target",
    [(source, target) for source in sorted(journal.TRADE_PLAN_STATUSES) for target in sorted(journal.TRADE_PLAN_STATUSES)],
)
def test_k23_patch_state_transition_full_matrix(
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    target: str,
) -> None:
    session = _UpdateSession({"id": 1, "user_id": 7, "ts_code": "600519.SH", "status": source})

    @contextmanager
    def scope() -> Iterator[_UpdateSession]:
        yield session

    monkeypatch.setattr(journal, "session_scope", scope)
    monkeypatch.setattr("src.services.watchlist_stage_service.advance_stage_safely", lambda *a, **k: None)
    allowed = target in journal.TRADE_PLAN_STATUS_TRANSITIONS[source]
    if allowed:
        assert journal.update_trade_plan(7, 1, {"status": target})["status"] == target
        assert len(session.sql) == 2
    else:
        with pytest.raises(ValueError, match="invalid trade plan status transition"):
            journal.update_trade_plan(7, 1, {"status": target})
        assert len(session.sql) == 1


def test_create_model_and_service_only_allow_draft_or_active(monkeypatch: pytest.MonkeyPatch) -> None:
    base = {"ts_code": "600519.SH", "direction": "BUY", "source_report_id": 3}
    assert TradePlanCreate(**base, status="DRAFT").status == "DRAFT"
    assert TradePlanCreate(**base, status="ACTIVE").status == "ACTIVE"
    with pytest.raises(ValueError):
        TradePlanCreate(**base, status="FILLED")

    monkeypatch.setattr(journal, "_source_report_for_user", lambda *a: {"subject_ts_code": None})
    monkeypatch.setattr(journal, "fetch_one_returning", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no insert")))
    with pytest.raises(ValueError, match="creation status"):
        journal.create_trade_plan(7, {**base, "status": "QUEUED"})


@pytest.mark.parametrize("explicit,expected", [(Decimal("0"), Decimal("0")), (None, Decimal("0.73"))])
def test_source_subject_and_confidence_none_zero_semantics(
    monkeypatch: pytest.MonkeyPatch,
    explicit: Decimal | None,
    expected: Decimal,
) -> None:
    captured: dict[str, Any] = {}
    report = {"subject_ts_code": None, "confidence": Decimal("0.73"), "account_id": None, "portfolio_id": None}
    monkeypatch.setattr(journal, "_source_report_for_user", lambda *a: report)
    monkeypatch.setattr(journal, "get_stock_name", lambda *_: "贵州茅台")
    monkeypatch.setattr(journal, "fetch_one_returning", lambda sql, params: captured.update(params) or {"id": 1, **params})
    row = journal.create_trade_plan(
        7,
        {
            "ts_code": "600519.SH",
            "direction": "BUY",
            "source_report_id": 3,
            "confidence": explicit,
            "status": "DRAFT",
        },
    )
    assert row["confidence"] == expected == captured["confidence"]

    report["subject_ts_code"] = "000001.SZ"
    with pytest.raises(ValueError, match="subject_ts_code"):
        journal.create_trade_plan(
            7,
            {"ts_code": "600519.SH", "direction": "BUY", "source_report_id": 3, "status": "DRAFT"},
        )


def _plan(**overrides: Any) -> dict[str, Any]:
    return {
        "id": 9,
        "user_id": 7,
        "account_id": 11,
        "ts_code": "600519.SH",
        "direction": "BUY",
        "status": "ACTIVE",
        "created_at": "2026-07-01 09:00:00",
        "valid_until": date(2026, 7, 31),
        "position_shares": Decimal("100"),
        "filled_shares": Decimal("0"),
        "fill_count": 0,
        **overrides,
    }


def _trade(trade_id: int = 1, **overrides: Any) -> dict[str, Any]:
    return {
        "id": trade_id,
        "user_id": 7,
        "account_id": 11,
        "ts_code": "600519.SH",
        "side": "BUY",
        "status": "ACTIVE",
        "trade_date": date(2026, 7, 10),
        "trade_time": None,
        "quantity": Decimal("40"),
        "price": Decimal("10"),
        "amount": None,
        "fee": Decimal("0"),
        "tax": Decimal("0"),
        **overrides,
    }


@pytest.mark.parametrize(
    "plan_change,trade_change,error",
    [
        ({}, {"user_id": 8}, "same owner"),
        ({}, {"account_id": None}, "account_id"),
        ({}, {"account_id": 12}, "same account"),
        ({}, {"ts_code": "000001.SZ"}, "same ts_code"),
        ({}, {"side": "SELL"}, "direction"),
        ({"direction": "REDUCE"}, {"side": "BUY"}, "direction"),
        ({}, {"status": "CANCELLED"}, "ACTIVE"),
        ({}, {"quantity": Decimal("0")}, "positive"),
        ({}, {"quantity": Decimal("NaN")}, "finite"),
        ({}, {"trade_date": date(2026, 6, 30)}, "earlier"),
        ({}, {"trade_date": date(2026, 8, 1)}, "later"),
        ({}, {"trade_date": "bad-date"}, "valid date"),
    ],
)
def test_link_rejection_matrix_has_no_mutation(
    plan_change: dict[str, Any],
    trade_change: dict[str, Any],
    error: str,
) -> None:
    plan = _plan(**plan_change)
    trade = _trade(**trade_change)
    before = (copy.deepcopy(plan), copy.deepcopy(trade))
    with pytest.raises(ValueError, match=error):
        journal._validate_trade_link(plan, trade)
    assert (plan, trade) == before


@pytest.mark.parametrize("direction,side", [("BUY", "BUY"), ("ADD", "BUY"), ("SELL", "SELL"), ("REDUCE", "SELL")])
def test_link_direction_groups_accept_only_the_k23_side(direction: str, side: str) -> None:
    assert journal._validate_trade_link(_plan(direction=direction), _trade(side=side)) == 11


class _MemoryDB:
    def __init__(
        self,
        *,
        plan: dict[str, Any],
        trades: list[dict[str, Any]],
        fills: set[tuple[int, int]] | None = None,
        start_barrier: threading.Barrier | None = None,
    ) -> None:
        self.plan = copy.deepcopy(plan)
        self.trades = {int(row["id"]): copy.deepcopy(row) for row in trades}
        self.fills = set(fills or set())
        self.lock = threading.Lock()
        self.start_barrier = start_barrier
        self.insert_count = 0
        self.sql: list[str] = []


class _MemorySession:
    def __init__(self, db: _MemoryDB) -> None:
        self.db = db
        self.acquired = False
        self.snapshot: tuple[dict[str, Any], set[tuple[int, int]], int] | None = None

    def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        values = params or {}
        self.db.sql.append(sql)
        if "SELECT * FROM trade_plans" in sql:
            self.db.lock.acquire()
            self.acquired = True
            self.snapshot = (copy.deepcopy(self.db.plan), set(self.db.fills), self.db.insert_count)
            if int(values["plan_id"]) != int(self.db.plan["id"]) or int(values["user_id"]) != int(self.db.plan["user_id"]):
                return _Result()
            return _Result([dict(self.db.plan)])
        if "SELECT * FROM account_trades" in sql and "LEFT JOIN" not in sql:
            row = self.db.trades.get(int(values["trade_id"]))
            return _Result([dict(row)]) if row and int(row["user_id"]) == int(values["user_id"]) else _Result()
        if "SELECT plan_id, trade_id" in sql:
            rows = [
                {"plan_id": plan_id, "trade_id": trade_id}
                for plan_id, trade_id in sorted(self.db.fills)
                if plan_id == int(values["plan_id"]) or trade_id == int(values["trade_id"])
            ]
            return _Result(rows)
        if "INSERT INTO trade_plan_fills" in sql:
            key = (int(values["plan_id"]), int(values["trade_id"]))
            if any(trade_id == key[1] and plan_id != key[0] for plan_id, trade_id in self.db.fills):
                raise ValueError("trade is already linked to another trade plan")
            self.db.fills.add(key)
            self.db.insert_count += 1
            return _Result()
        if "WITH fill_stats AS" in sql:
            fill_trades = [self.db.trades[trade_id] for plan_id, trade_id in self.db.fills if plan_id == int(values["plan_id"])]
            total = sum((Decimal(str(row["quantity"])) for row in fill_trades), Decimal("0"))
            weighted = sum((Decimal(str(row["price"])) * Decimal(str(row["quantity"])) for row in fill_trades), Decimal("0"))
            latest = max(
                fill_trades,
                key=lambda row: (str(row["trade_date"]), str(row.get("trade_time") or "00:00:00"), int(row["id"])),
            )
            return _Result(
                [
                    {
                        "filled_shares": total,
                        "fill_count": len(fill_trades),
                        "filled_price": weighted / total,
                        "linked_trade_id": latest["id"],
                        "filled_at": f"{latest['trade_date']} {latest.get('trade_time') or '00:00:00'}",
                    }
                ]
            )
        if "LEFT JOIN trade_plan_fills" in sql:
            plan_id = int(values["plan_id"])
            rows = []
            for row in sorted(
                self.db.trades.values(),
                key=lambda item: (str(item["trade_date"]), str(item.get("trade_time") or ""), int(item["id"])),
            ):
                if (
                    int(row["user_id"]) == int(values["user_id"])
                    and int(row["account_id"]) == int(values["account_id"])
                    and row["ts_code"] == values["ts_code"]
                    and row["status"] == "ACTIVE"
                ):
                    rows.append({**row, "_is_plan_fill": (plan_id, int(row["id"])) in self.db.fills})
            return _Result(rows)
        if "UPDATE trade_plans" in sql:
            self.db.plan.update(values)
            return _Result([dict(self.db.plan)])
        raise AssertionError(sql)

    def rollback(self) -> None:
        if self.snapshot is not None:
            self.db.plan, self.db.fills, self.db.insert_count = copy.deepcopy(self.snapshot[0]), set(self.snapshot[1]), self.snapshot[2]

    def close(self) -> None:
        if self.acquired:
            self.db.lock.release()
            self.acquired = False


def _memory_scope(db: _MemoryDB):
    @contextmanager
    def scope() -> Iterator[_MemorySession]:
        if db.start_barrier is not None:
            db.start_barrier.wait(timeout=5)
        session = _MemorySession(db)
        try:
            yield session
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    return scope


def test_link_partial_then_idempotent_and_account_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _MemoryDB(plan=_plan(account_id=None), trades=[_trade(quantity=Decimal("40"))])
    monkeypatch.setattr(journal, "session_scope", _memory_scope(db))
    first = journal.link_trade(7, 9, 1)
    repeated = journal.link_trade(7, 9, 1)
    assert first["status"] == "QUEUED"
    assert first["account_id"] == 11 and first["filled_shares"] == Decimal("40") and first["fill_count"] == 1
    assert repeated["linked_trade_id"] == 1
    assert db.fills == {(9, 1)} and db.insert_count == 1


def test_link_missing_target_completes_on_first_fill(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _MemoryDB(plan=_plan(position_shares=None), trades=[_trade(quantity=Decimal("1"))])
    monkeypatch.setattr(journal, "session_scope", _memory_scope(db))
    assert journal.link_trade(7, 9, 1)["status"] == "FILLED"


def test_trade_cannot_be_reused_across_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _MemoryDB(plan=_plan(id=9), trades=[_trade()], fills={(8, 1)})
    monkeypatch.setattr(journal, "session_scope", _memory_scope(db))
    with pytest.raises(ValueError, match="another trade plan"):
        journal.link_trade(7, 9, 1)
    assert db.fills == {(8, 1)} and db.insert_count == 0


def test_two_concurrent_fills_have_no_lost_update_and_deterministic_latest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    barrier = threading.Barrier(2)
    db = _MemoryDB(
        plan=_plan(position_shares=Decimal("100")),
        trades=[
            _trade(1, quantity=Decimal("60"), price=Decimal("10"), trade_date=date(2026, 7, 10)),
            _trade(2, quantity=Decimal("40"), price=Decimal("12"), trade_date=date(2026, 7, 11)),
        ],
        start_barrier=barrier,
    )
    monkeypatch.setattr(journal, "session_scope", _memory_scope(db))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda trade_id: journal.link_trade(7, 9, trade_id), (1, 2)))
    assert {row["status"] for row in results} == {"QUEUED", "FILLED"}
    assert db.plan["status"] == "FILLED"
    assert db.plan["filled_shares"] == Decimal("100") and db.plan["fill_count"] == 2
    assert db.plan["filled_price"] == Decimal("10.8")
    assert db.plan["linked_trade_id"] == 2 and db.fills == {(9, 1), (9, 2)}
    lock_sql = "\n".join(db.sql)
    assert (
        lock_sql.index("SELECT * FROM trade_plans")
        < lock_sql.index("SELECT * FROM account_trades")
        < lock_sql.index("SELECT plan_id, trade_id")
    )
    assert "FOR UPDATE" in lock_sql


def test_sell_fill_realized_pnl_comes_from_full_account_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _MemoryDB(
        plan=_plan(direction="SELL", position_shares=Decimal("40")),
        trades=[
            _trade(1, side="BUY", quantity=Decimal("100"), price=Decimal("10"), fee=Decimal("1"), trade_date=date(2026, 7, 2)),
            _trade(2, side="SELL", quantity=Decimal("40"), price=Decimal("12"), fee=Decimal("0.4"), tax=Decimal("0.4")),
        ],
    )
    monkeypatch.setattr(journal, "session_scope", _memory_scope(db))
    row = journal.link_trade(7, 9, 2)
    assert row["realized_pnl"] == Decimal("78.80")
    assert row["realized_pnl_ratio"] == Decimal("78.80") / (Decimal("10.01") * Decimal("40"))
    assert "evaluated_at" not in next(sql for sql in db.sql if "UPDATE trade_plans" in sql)


def test_replay_failure_rolls_back_fill_and_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    original = _plan()
    db = _MemoryDB(plan=original, trades=[_trade()])
    monkeypatch.setattr(journal, "session_scope", _memory_scope(db))
    monkeypatch.setattr(journal, "_linked_fills_realized_pnl", lambda rows: (_ for _ in ()).throw(RuntimeError("replay failed")))
    with pytest.raises(RuntimeError, match="replay failed"):
        journal.link_trade(7, 9, 1)
    assert db.plan == original and db.fills == set() and db.insert_count == 0


@pytest.mark.parametrize(
    "direction,expected",
    [("BUY", Decimal("0.1")), ("ADD", Decimal("0.1")), ("SELL", Decimal("-0.1")), ("REDUCE", Decimal("-0.1"))],
)
def test_tn_four_direction_signs(direction: str, expected: Decimal) -> None:
    assert Decimal(str(reviews._signed_ret(0.1, direction))) == expected


@pytest.mark.parametrize(
    "direction,bar,needle",
    [
        ("BUY", {"low": 89, "high": 100}, "止损"),
        ("ADD", {"low": 100, "high": 121}, "止盈"),
        ("SELL", {"low": 100, "high": 111}, "止损"),
        ("REDUCE", {"low": 79, "high": 100}, "止盈"),
    ],
)
def test_stop_four_direction_boundaries(direction: str, bar: dict[str, Any], needle: str) -> None:
    reason = reviews._stop_hit_reason(
        {"direction": direction, "stop_loss_price": 110 if direction in {"SELL", "REDUCE"} else 90,
         "take_profit_price": 80 if direction in {"SELL", "REDUCE"} else 120},
        bar,
    )
    assert reason is not None and needle in reason


def test_tn_writes_only_simulated_values_and_evaluated_at(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "id": 1, "user_id": 7, "ts_code": "600519.SH", "direction": "BUY", "plan_price": 100,
        "position_shares": 10, "created_at": "2026-07-01", "status": "ACTIVE",
    }
    monkeypatch.setattr(reviews, "_review_row_exists", lambda *a: False)
    monkeypatch.setattr(reviews, "_adj_factor_on_or_before", lambda *a: None)
    monkeypatch.setattr(reviews, "_bars_after", lambda *a, **k: [{"trade_date": "2026-07-02", "close": 110}] * 5)
    monkeypatch.setattr(reviews, "produce_review_due", lambda **kw: {"created": True})
    captured: list[str] = []
    monkeypatch.setattr(reviews, "execute", lambda sql, params: captured.append(sql) or 1)
    reviews._evaluate_plan_horizons(plan)
    sql = "\n".join(captured)
    assert "simulated_return_ratio" in sql and "simulated_pnl" in sql and "evaluated_at" in sql
    assert "realized_pnl" not in sql


def test_expiry_retries_missing_review_and_never_uses_evaluated_at(monkeypatch: pytest.MonkeyPatch) -> None:
    sql_seen: list[str] = []
    row = {"id": 3, "user_id": 7, "ts_code": "600519.SH", "stock_name": None, "valid_until": "2026-07-01"}

    def fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        sql_seen.append(sql)
        return [] if "RETURNING plan.id" in sql else [row]

    attempts = iter((False, True))
    monkeypatch.setattr(producers, "fetch_all", fetch)
    monkeypatch.setattr(producers, "produce_review_due", lambda **kw: {"created": next(attempts)})
    assert producers.scan_expired_trade_plans()["created"] == 0
    assert producers.scan_expired_trade_plans()["created"] == 1
    combined = "\n".join(sql_seen)
    assert "status IN ('ACTIVE', 'QUEUED')" in combined
    assert "status IN ('EXPIRED', 'FILLED')" in combined and "NOT EXISTS" in combined
    assert "evaluated_at" not in combined


def test_public_trade_plan_fields_are_additive() -> None:
    row = TradePlan(
        id=1,
        status="QUEUED",
        source_report_id=2,
        filled_shares=12.5,
        fill_count=2,
        simulated_pnl=3.4,
        simulated_return_ratio=0.02,
    ).model_dump()
    assert row["filled_shares"] == 12.5 and row["fill_count"] == 2
    assert row["simulated_pnl"] == 3.4 and row["simulated_return_ratio"] == 0.02


def test_migration_108_preflight_backfill_and_lossy_guard_source_order() -> None:
    path = Path("alembic/versions/20260719_108_trade_plan_fills.py")
    source = path.read_text(encoding="utf-8")
    assert 'revision: str = "20260719_108"' in source and 'down_revision: str | None = "20260719_107"' in source
    upgrade = inspect.cleandoc(source[source.index("def upgrade()") : source.index("def downgrade()")])
    assert upgrade.index("_preflight_legacy_links()") < upgrade.index("op.add_column") < upgrade.index("op.create_table")
    for reason in (
        "ambiguous_actual_simulated_origin", "dangling_trade", "trade_reused_across_plans", "cross_owner", "cross_account", "cross_symbol",
        "direction_mismatch", "trade_not_active", "non_positive_quantity", "invalid_trade_date",
    ):
        assert reason in source
    assert 'sa.PrimaryKeyConstraint("plan_id", "trade_id"' in source
    assert 'sa.UniqueConstraint("trade_id"' in source
    assert 'ondelete="CASCADE"' in source and 'ondelete="RESTRICT"' in source
    assert "INSERT INTO trade_plan_fills" in source and "SUM(t.quantity)" in source
    assert "simulated_pnl = realized_pnl" in source and "realized_pnl = NULL" in source
    assert "WHERE evaluated_at IS NOT NULL\n  AND linked_trade_id IS NULL" in source
    assert "action_queue" not in source
    assert "ANALYZE trade_plan_fills" in source and "ANALYZE trade_plans" in source
    assert "ALLOW_LOSSY_DOWNGRADE_108" in source and "LOSSY" in source


def _load_migration_108() -> Any:
    path = Path("alembic/versions/20260719_108_trade_plan_fills.py")
    spec = importlib.util.spec_from_file_location("test_migration_108", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_108_four_legacy_origin_quadrants_are_disjoint() -> None:
    migration = _load_migration_108()
    preflight = " ".join(migration._LEGACY_LINK_PREFLIGHT_SQL.split())
    separation = " ".join(migration._SEPARATE_SIMULATED_VALUES_SQL.split())
    assert "WHERE p.linked_trade_id IS NOT NULL" in preflight
    assert "WHEN p.evaluated_at IS NOT NULL THEN 'ambiguous_actual_simulated_origin'" in preflight
    assert "WHERE evaluated_at IS NOT NULL AND linked_trade_id IS NULL" in separation

    outcomes = {}
    for linked, evaluated in ((False, False), (False, True), (True, False), (True, True)):
        if linked and evaluated:
            outcome = "fail_ambiguous"
        elif evaluated and not linked:
            outcome = "move_simulated_clear_actual"
        elif linked:
            outcome = "backfill_fill_preserve_actual"
        else:
            outcome = "preserve_actual"
        outcomes[(linked, evaluated)] = outcome
    assert outcomes == {
        (False, False): "preserve_actual",
        (False, True): "move_simulated_clear_actual",
        (True, False): "backfill_fill_preserve_actual",
        (True, True): "fail_ambiguous",
    }


def test_migration_108_ambiguous_row_fails_before_any_ddl_or_dml(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = _load_migration_108()
    writes: list[str] = []
    reads: list[str] = []

    class Result:
        def mappings(self) -> "Result":
            return self

        def first(self) -> dict[str, Any]:
            return {"plan_id": 17, "trade_id": 29, "reason": "ambiguous_actual_simulated_origin"}

    class Bind:
        def execute(self, statement: Any) -> Result:
            reads.append(str(statement))
            return Result()

    class FakeOp:
        def get_bind(self) -> Bind:
            return Bind()

        def add_column(self, *args: Any, **kwargs: Any) -> None:
            writes.append("add_column")

        def create_table(self, *args: Any, **kwargs: Any) -> None:
            writes.append("create_table")

        def execute(self, *args: Any, **kwargs: Any) -> None:
            writes.append("execute")

    monkeypatch.setattr(migration, "op", FakeOp())
    with pytest.raises(RuntimeError, match="ambiguous_actual_simulated_origin"):
        migration.upgrade()
    assert len(reads) == 1 and "linked_trade_id IS NOT NULL" in reads[0]
    assert writes == []


def test_schema_snapshot_contains_fill_ledger_and_new_columns() -> None:
    source = Path("src/infrastructure/schema.py").read_text(encoding="utf-8")
    for token in ("filled_shares", "fill_count", "simulated_pnl", "simulated_return_ratio"):
        assert token in source
    assert "CREATE TABLE IF NOT EXISTS trade_plan_fills" in source
    assert "PRIMARY KEY (plan_id, trade_id)" in source and "UNIQUE (trade_id)" in source
    assert '"trade_plan_fills"' in source
