from __future__ import annotations

import inspect
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from src.api import alert_rule_routes
from src.services.alert_rule import crud, evaluation, helpers
from src.services.ops.auth_service import CurrentUser


pytestmark = pytest.mark.unit


def _insert_capture(monkeypatch: pytest.MonkeyPatch) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    writes: list[dict[str, Any]] = []
    ownership: list[dict[str, Any]] = []

    def insert(_sql: str, params: dict[str, Any]) -> dict[str, Any]:
        writes.append(dict(params))
        return {"id": len(writes), **params}

    def owned(**kwargs: Any) -> dict[str, Any]:
        ownership.append(dict(kwargs))
        return {"id": kwargs["account_id"], "user_id": kwargs["user_id"]}

    monkeypatch.setattr(crud, "fetch_one_returning", insert)
    monkeypatch.setattr(crud, "get_stock_name", lambda _ts_code: "测试股")
    monkeypatch.setattr(helpers, "assert_account_owned", owned)
    return writes, ownership


@pytest.mark.parametrize(
    "rule_type",
    ["PRICE_REACH_BUY", "PRICE_REACH_SELL", "STOP_LOSS", "TAKE_PROFIT"],
)
@pytest.mark.parametrize("invalid", [None, Decimal("0"), Decimal("-0.01")])
def test_active_price_rules_require_positive_threshold_and_write_nothing(
    monkeypatch: pytest.MonkeyPatch,
    rule_type: str,
    invalid: Decimal | None,
) -> None:
    writes, _ownership = _insert_capture(monkeypatch)

    with pytest.raises(ValueError, match="threshold_value must be positive"):
        crud.create_alert_rule(
            7,
            {"ts_code": "000001.SZ", "rule_type": rule_type, "threshold_value": invalid},
        )

    assert writes == []


@pytest.mark.parametrize(
    "rule_type",
    ["PRICE_REACH_BUY", "PRICE_REACH_SELL", "STOP_LOSS", "TAKE_PROFIT"],
)
def test_active_price_rules_accept_positive_threshold(
    monkeypatch: pytest.MonkeyPatch,
    rule_type: str,
) -> None:
    writes, _ownership = _insert_capture(monkeypatch)

    row = crud.create_alert_rule(
        7,
        {"ts_code": "000001.SZ", "rule_type": rule_type, "threshold_value": Decimal("0.01")},
    )

    assert row["status"] == "ACTIVE"
    assert writes[0]["threshold_value"] == Decimal("0.01")


def test_create_and_update_share_terminal_active_validator(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, dict[str, Any]]] = []
    monkeypatch.setattr(crud, "_validate_active_rule", lambda user_id, row: calls.append((user_id, dict(row))))
    monkeypatch.setattr(crud, "get_stock_name", lambda _ts_code: "测试股")
    monkeypatch.setattr(crud, "fetch_one_returning", lambda _sql, params: {"id": 1, **params})

    crud.create_alert_rule(
        7,
        {"ts_code": "000001.SZ", "rule_type": "PRICE_REACH_BUY", "threshold_value": 10},
    )
    monkeypatch.setattr(
        crud,
        "fetch_one",
        lambda *_args, **_kwargs: {
            "id": 1,
            "user_id": 7,
            "ts_code": "000001.SZ",
            "rule_type": "PRICE_REACH_BUY",
            "threshold_value": Decimal("10"),
            "status": "PAUSED",
        },
    )
    crud.update_alert_rule(7, 1, {"status": "ACTIVE"})

    assert [item[0] for item in calls] == [7, 7]
    assert calls[0][1]["status"] == "ACTIVE"
    assert calls[1][1]["status"] == "ACTIVE"


def test_paused_incomplete_draft_is_allowed_but_reactivation_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes, _ownership = _insert_capture(monkeypatch)
    draft = crud.create_alert_rule(
        7,
        {"ts_code": "000001.SZ", "rule_type": "DROP_BELOW_COST_PCT", "status": "PAUSED"},
    )
    monkeypatch.setattr(crud, "fetch_one", lambda *_args, **_kwargs: dict(draft))

    with pytest.raises(ValueError, match="requires an owned account_id"):
        crud.update_alert_rule(7, int(draft["id"]), {"status": "ACTIVE"})

    assert len(writes) == 1


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ({}, "requires an owned account_id"),
        ({"account_id": 17, "threshold_value": -1}, "non-negative"),
        ({"account_id": 17, "threshold_value": "invalid"}, "numeric value is invalid"),
        ({"account_id": 17, "params": {"cost_pct": "invalid"}}, "non-negative number"),
    ],
)
def test_active_cost_rule_invalid_matrix_is_fail_closed_before_write(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
    error: str,
) -> None:
    writes, _ownership = _insert_capture(monkeypatch)

    with pytest.raises(ValueError, match=error):
        crud.create_alert_rule(
            7,
            {"ts_code": "000001.SZ", "rule_type": "DROP_BELOW_COST_PCT", **payload},
        )

    assert writes == []


def test_active_cost_rule_cross_owner_is_400_and_zero_write(monkeypatch: pytest.MonkeyPatch) -> None:
    writes, _ownership = _insert_capture(monkeypatch)
    monkeypatch.setattr(
        helpers,
        "assert_account_owned",
        lambda **_kwargs: (_ for _ in ()).throw(LookupError("not owned")),
    )

    with pytest.raises(ValueError, match="not owned by current user"):
        crud.create_alert_rule(
            7,
            {
                "ts_code": "000001.SZ",
                "rule_type": "DROP_BELOW_COST_PCT",
                "account_id": 91,
                "threshold_value": 0,
            },
        )

    assert writes == []


def test_active_cost_rule_preserves_zero_with_explicit_owned_account(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes, ownership = _insert_capture(monkeypatch)

    row = crud.create_alert_rule(
        7,
        {
            "ts_code": "000001.SZ",
            "rule_type": "DROP_BELOW_COST_PCT",
            "account_id": 91,
            "threshold_value": 0,
        },
    )

    assert row["threshold_value"] == Decimal("0")
    assert ownership == [{"user_id": 7, "account_id": 91}]
    assert len(writes) == 1


def test_cost_position_lookup_is_exact_account_tenant_code_and_active(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fetch(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update({"sql": sql, "params": params})
        return {"avg_cost": Decimal("10")}

    monkeypatch.setattr(evaluation, "fetch_one", fetch)
    row = evaluation._latest_account_position(
        {"user_id": 7, "account_id": 91, "ts_code": "000001.SZ"},
    )

    assert row == {"avg_cost": Decimal("10")}
    sql = " ".join(captured["sql"].split())
    assert "user_id = :user_id" in sql
    assert "account_id = :account_id" in sql
    assert "ts_code = :ts_code" in sql
    assert "status = 'ACTIVE'" in sql
    assert ":account_id IS NULL" not in sql
    assert captured["params"] == {"user_id": 7, "account_id": 91, "ts_code": "000001.SZ"}


def test_stored_active_cost_rule_without_account_has_zero_side_effects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(evaluation, "_latest_price", lambda *_args: pytest.fail("quote must not run"))
    monkeypatch.setattr(evaluation, "execute", lambda *_args, **_kwargs: pytest.fail("write must not run"))
    monkeypatch.setattr(
        evaluation,
        "_persist_alert_trigger_transaction",
        lambda *_args, **_kwargs: pytest.fail("trigger/action must not run"),
    )
    monkeypatch.setattr(evaluation, "notify", lambda *_args, **_kwargs: pytest.fail("notify must not run"))

    result = evaluation.evaluate_alert_rule(
        {
            "id": 8,
            "user_id": 7,
            "account_id": None,
            "ts_code": "000001.SZ",
            "rule_type": "DROP_BELOW_COST_PCT",
            "status": "ACTIVE",
            "threshold_value": 0,
        },
        now=datetime(2026, 7, 20, 10),
        _expiry_checked=True,
    )

    assert result["triggered"] is False
    assert result["evidence"] == {"metric": "rule_not_evaluated", "reason": "invalid_active_rule"}


def test_stored_cost_rule_without_exact_owned_position_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries: list[dict[str, Any]] = []
    monkeypatch.setattr(evaluation, "_latest_price", lambda _ts_code: {"price": "9.5"})
    monkeypatch.setattr(
        evaluation,
        "fetch_one",
        lambda _sql, params: queries.append(dict(params)) or None,
    )
    monkeypatch.setattr(evaluation, "execute", lambda *_args, **_kwargs: pytest.fail("write must not run"))
    monkeypatch.setattr(
        evaluation,
        "_persist_alert_trigger_transaction",
        lambda *_args, **_kwargs: pytest.fail("trigger/action must not run"),
    )
    monkeypatch.setattr(evaluation, "notify", lambda *_args, **_kwargs: pytest.fail("notify must not run"))

    result = evaluation.evaluate_alert_rule(
        {
            "id": 9,
            "user_id": 7,
            "account_id": 91,
            "ts_code": "000001.SZ",
            "rule_type": "DROP_BELOW_COST_PCT",
            "status": "ACTIVE",
            "threshold_value": 0,
        },
        now=datetime(2026, 7, 20, 10),
        _expiry_checked=True,
    )

    assert queries == [{"user_id": 7, "account_id": 91, "ts_code": "000001.SZ"}]
    assert result["triggered"] is False
    assert result["evidence"]["reason"] == "active_account_position_not_found"


def test_event_window_uses_shanghai_wall_clock_for_default_and_aware_instants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, dict[str, Any]]] = []
    instant = datetime(2026, 7, 18, 16, 30, tzinfo=timezone.utc)
    monkeypatch.setattr(helpers, "_aware_utc_now", lambda: instant)
    monkeypatch.setattr(evaluation, "_impact_table_name", lambda: "event_stock_impacts")
    monkeypatch.setattr(evaluation, "_event_record_table_name", lambda: "event_records")
    monkeypatch.setattr(
        evaluation,
        "fetch_all",
        lambda sql, params: captured.append((sql, dict(params))) or [],
    )
    rule = {"ts_code": "000001.SZ"}
    values = [
        None,
        instant,
        instant.astimezone(ZoneInfo("Asia/Shanghai")),
        instant.astimezone(ZoneInfo("Pacific/Honolulu")),
        instant.astimezone(ZoneInfo("Asia/Tokyo")),
    ]

    for value in values:
        evaluation._major_negative_event_rows(
            rule,
            lookback_days=5,
            event_types=[],
            now=value,
        )

    assert [params["now"] for _sql, params in captured] == [datetime(2026, 7, 19, 0, 30)] * 5
    normalized = " ".join(captured[0][0].split())
    assert ">= CAST(:now AS timestamp) -" in normalized
    assert "<= CAST(:now AS timestamp)" in normalized
    assert "LIMIT 50" in normalized


def test_naive_event_now_remains_shanghai_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(evaluation, "_impact_table_name", lambda: "event_stock_impacts")
    monkeypatch.setattr(evaluation, "_event_record_table_name", lambda: "event_records")
    monkeypatch.setattr(evaluation, "fetch_all", lambda _sql, params: captured.update(params) or [])

    evaluation._major_negative_event_rows(
        {"ts_code": "000001.SZ"},
        lookback_days=5,
        event_types=[],
        now=datetime(2026, 7, 20, 9, 31),
    )

    assert captured["now"] == datetime(2026, 7, 20, 9, 31)


def test_expiry_none_bind_is_explicit_bigint_and_executes_one_bounded_dml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        evaluation,
        "execute",
        lambda sql, params: calls.append((sql, dict(params))) or 2,
    )

    expired = evaluation._expire_active_rules(
        as_of_date=date(2026, 7, 20),
        limit=100,
        rule_id=None,
    )

    assert expired == 2
    assert len(calls) == 1
    sql, params = calls[0]
    normalized = " ".join(sql.split())
    assert normalized.count("CAST(:rule_id AS BIGINT)") == 2
    assert "ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED" in normalized
    assert params == {"as_of_date": date(2026, 7, 20), "limit": 100, "rule_id": None}


def test_expiry_large_bigint_bind_only_selects_requested_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    big_id = 9_000_000_000_000_001
    rows = {
        1: {"status": "ACTIVE", "valid_until": date(2026, 7, 19)},
        big_id: {"status": "ACTIVE", "valid_until": date(2026, 7, 19)},
    }
    calls = 0

    def execute(_sql: str, params: dict[str, Any]) -> int:
        nonlocal calls
        calls += 1
        requested = params["rule_id"]
        candidates = [
            rule_id
            for rule_id, row in sorted(rows.items())
            if row["status"] == "ACTIVE"
            and row["valid_until"] < params["as_of_date"]
            and (requested is None or rule_id == requested)
        ][: params["limit"]]
        for rule_id in candidates:
            rows[rule_id]["status"] = "EXPIRED"
        return len(candidates)

    monkeypatch.setattr(evaluation, "execute", execute)

    expired = evaluation._expire_active_rules(
        as_of_date=date(2026, 7, 20),
        limit=100,
        rule_id=big_id,
    )

    assert expired == 1
    assert calls == 1
    assert rows[1]["status"] == "ACTIVE"
    assert rows[big_id]["status"] == "EXPIRED"


def test_batch_expires_yesterday_before_evaluation_today_remains_and_second_run_is_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = date(2026, 7, 20)
    rules = [
        {
            "id": 1,
            "user_id": 7,
            "ts_code": "000001.SZ",
            "rule_type": "PRICE_REACH_BUY",
            "status": "ACTIVE",
            "threshold_value": Decimal("1"),
            "comparator": "LTE",
            "valid_until": as_of - timedelta(days=1),
        },
        {
            "id": 2,
            "user_id": 7,
            "ts_code": "000002.SZ",
            "rule_type": "PRICE_REACH_BUY",
            "status": "ACTIVE",
            "threshold_value": Decimal("1"),
            "comparator": "LTE",
            "valid_until": as_of,
        },
    ]
    dml: list[str] = []

    def execute(sql: str, _params: dict[str, Any]) -> int:
        dml.append(sql)
        if "WITH candidates AS MATERIALIZED" in sql:
            changed = 0
            for rule in rules:
                if rule["status"] == "ACTIVE" and rule["valid_until"] < as_of:
                    rule["status"] = "EXPIRED"
                    changed += 1
            return changed
        if "last_evaluated_at" in sql:
            return 1
        pytest.fail("no trigger/action writes expected")

    monkeypatch.setattr(evaluation, "execute", execute)
    monkeypatch.setattr(
        evaluation,
        "fetch_all",
        lambda *_args, **_kwargs: [dict(rule) for rule in rules if rule["status"] == "ACTIVE"],
    )
    monkeypatch.setattr(evaluation, "_latest_price", lambda _ts_code: {"price": "10"})
    monkeypatch.setattr(
        evaluation,
        "_persist_alert_trigger_transaction",
        lambda *_args, **_kwargs: pytest.fail("expired/non-hit rules must not create trigger/action"),
    )
    monkeypatch.setattr(evaluation, "notify", lambda *_args, **_kwargs: pytest.fail("notify must not run"))

    first = evaluation.evaluate_alert_rules(limit=50, now=datetime(2026, 7, 20, 9))
    second = evaluation.evaluate_alert_rules(limit=50, now=datetime(2026, 7, 20, 9, 1))

    assert first == {"evaluated": 1, "triggered": 0, "expired": 1, "errors": []}
    assert second == {"evaluated": 1, "triggered": 0, "expired": 0, "errors": []}
    assert [rule["status"] for rule in rules] == ["EXPIRED", "ACTIVE"]
    assert sum("WITH candidates AS MATERIALIZED" in sql for sql in dml) == 2


def test_single_rule_expiry_gate_cannot_be_bypassed(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: list[str] = []

    def execute(sql: str, _params: dict[str, Any]) -> int:
        writes.append(sql)
        return 1

    monkeypatch.setattr(evaluation, "execute", execute)
    monkeypatch.setattr(evaluation, "_latest_price", lambda *_args: pytest.fail("quote must not run"))
    monkeypatch.setattr(
        evaluation,
        "_persist_alert_trigger_transaction",
        lambda *_args, **_kwargs: pytest.fail("trigger/action must not run"),
    )

    result = evaluation.evaluate_alert_rule(
        {
            "id": 3,
            "user_id": 7,
            "ts_code": "000001.SZ",
            "rule_type": "PRICE_REACH_BUY",
            "status": "ACTIVE",
            "threshold_value": 10,
            "valid_until": date(2026, 7, 19),
        },
        now=datetime(2026, 7, 20, 9),
    )

    assert result["evidence"]["reason"] == "expired"
    assert len(writes) == 1
    assert "status = 'EXPIRED'" in writes[0]


@pytest.mark.parametrize("raw", [-1, "not-a-number"])
def test_public_create_maps_invalid_numeric_threshold_to_existing_400(
    monkeypatch: pytest.MonkeyPatch,
    raw: int | str,
) -> None:
    payload = alert_rule_routes.AlertRuleCreate(
        ts_code="000001.SZ",
        rule_type="DROP_BELOW_COST_PCT",
        account_id=91,
        threshold_value=raw,
    )
    monkeypatch.setattr(alert_rule_routes.service, "get_stock_name", lambda _ts_code: "测试股")
    monkeypatch.setattr(
        alert_rule_routes.service,
        "fetch_one_returning",
        lambda *_args, **_kwargs: pytest.fail("invalid request must not write"),
    )
    monkeypatch.setattr(alert_rule_routes.service, "assert_account_owned", lambda **_kwargs: {"id": 91})
    user = CurrentUser(7, "tester", None, None, "USER", "ACTIVE")

    with pytest.raises(HTTPException) as exc_info:
        alert_rule_routes.create_alert_rule_api(payload, user)

    assert exc_info.value.status_code == 400
    assert "invalid" in exc_info.value.detail or "non-negative" in exc_info.value.detail


def test_source_guards_pin_active_validation_expiry_and_bounded_event_window() -> None:
    crud_source = Path(inspect.getsourcefile(crud) or "").read_text(encoding="utf-8")
    evaluation_source = Path(inspect.getsourcefile(evaluation) or "").read_text(encoding="utf-8")

    assert crud_source.count("_validate_active_rule(int(user_id), terminal)") == 2
    assert ":account_id IS NULL" not in inspect.getsource(evaluation._latest_account_position)
    event_source = inspect.getsource(evaluation._major_negative_event_rows)
    assert "AT TIME ZONE 'Asia/Shanghai'" in event_source
    assert "<= CAST(:now AS timestamp)" in event_source
    expiry_source = inspect.getsource(evaluation._expire_active_rules)
    assert expiry_source.count("CAST(:rule_id AS BIGINT)") == 2
    assert "LIMIT :limit" in expiry_source
    assert "FOR UPDATE SKIP LOCKED" in expiry_source
    assert "valid_until < :as_of_date" in expiry_source
    assert "evaluate_alert_rules" in evaluation_source
