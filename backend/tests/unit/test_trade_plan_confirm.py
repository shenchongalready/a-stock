"""K-6/K-23 确认执行·仅模拟。
★红线:execute 真值 400·响应恒 simulated:true·零真实下单分支；四方向、账户容量与
可交易性硬事实均 fail-closed，只有展示行情可弱降级。"""
from __future__ import annotations

import inspect
from collections import Counter
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_PLAN = {
    "id": 11, "direction": "BUY", "ts_code": "600519.SH", "account_id": 3,
    "plan_price": "100", "stop_loss_price": "95", "take_profit_price": "115",
    "position_shares": "200", "position_pct": None,
}
_OVERVIEW = {
    "total_assets": 200000,
    "cash_balance": 100000,
    "positions": [{"ts_code": "600519.SH", "market_value": 20000}],
}
_POSITIONS = [
    {
        "ts_code": "600519.SH",
        "quantity": 200,
        "available_quantity": 200,
        "market_value": 20000,
    }
]
_SNAPSHOT_OK = {"is_tradable": True, "can_enter": True, "can_exit": True, "reasons": []}


def _wire(
    monkeypatch,
    *,
    plan=None,
    overview=_OVERVIEW,
    positions=_POSITIONS,
    snapshot=_SNAPSHOT_OK,
    quote="ok",
    calls: Counter | None = None,
):
    import src.services.account.account_workspace_service as aws
    import src.services.market.tradable_universe_service as tus
    import src.services.ops.trade_plan_confirm_service as svc
    import src.services.providers.tencent_quote_service as tqs

    call_counts = calls if calls is not None else Counter()

    def _plan(uid, pid):
        call_counts["plan"] += 1
        return dict(plan or _PLAN)

    def _snapshot(code, **kw):
        call_counts["snapshot"] += 1
        if isinstance(snapshot, BaseException):
            raise snapshot
        return dict(snapshot) if isinstance(snapshot, dict) else snapshot

    def _overview(*args, **kwargs):
        call_counts["overview"] += 1
        assert kwargs.get("realtime") is False
        if overview is None:
            raise LookupError("no account")
        if isinstance(overview, BaseException):
            raise overview
        return dict(overview)

    def _positions(*args, **kwargs):
        call_counts["positions"] += 1
        assert kwargs.get("realtime") is False
        if isinstance(positions, BaseException):
            raise positions
        return [dict(row) for row in positions] if positions is not None else None

    monkeypatch.setattr(svc, "get_trade_plan", _plan)
    monkeypatch.setattr(tus, "tradable_snapshot", _snapshot)
    monkeypatch.setattr(aws, "account_overview", _overview)
    monkeypatch.setattr(aws, "list_positions", _positions)
    if quote == "ok":
        def _quotes(codes):
            call_counts["quotes"] += 1
            return [SimpleNamespace(name="贵州茅台", price=100.5, pct_chg=1.2)]
    else:
        def _quotes(codes):
            call_counts["quotes"] += 1
            raise RuntimeError("quote down")
    monkeypatch.setattr(tqs, "fetch_realtime_quotes", _quotes)
    return svc


# ─────────────── ★安全红线 ───────────────


def test_execute_true_rejected_before_anything(monkeypatch):
    import src.services.ops.trade_plan_confirm_service as svc

    called: list[Any] = []
    monkeypatch.setattr(svc, "get_trade_plan", lambda *a: called.append(a))
    with pytest.raises(ValueError, match="research-only"):
        svc.confirm_trade_plan_simulation(7, 11, {"simulate": True, "execute": True})
    assert not called  # 红线前置于一切(连 plan 都不读)


def test_route_converts_execute_to_400():
    from fastapi import HTTPException

    import src.api.decision_journal_routes as routes

    payload = routes.TradePlanConfirmRequest(simulate=True, execute=True)
    user = SimpleNamespace(id=7)
    with pytest.raises(HTTPException) as exc_info:
        routes.confirm_trade_plan_api(11, payload, user)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 400


def test_no_real_order_path_in_module():
    import src.services.ops.trade_plan_confirm_service as svc

    code = "\n".join(line.split("#")[0] for line in inspect.getsource(svc).splitlines())
    # 零 execute 路径:不 import 任何写成交/下单通道(真实成交=券商侧+link-trade·不经本模块)
    for needle in ("insert_account_trade", "create_trade", "trade_write", "INSERT INTO account_trades"):
        assert needle not in code, f"仅模拟模块出现下单通道:{needle}"


def test_simulated_always_true(monkeypatch):
    svc = _wire(monkeypatch)
    out = svc.confirm_trade_plan_simulation(7, 11, {"simulate": True, "execute": False})
    assert out["simulated"] is True


# ─────────────── verdict 三态聚合 + 各 check ───────────────


def test_all_pass_verdict_ok_and_preview_math(monkeypatch):
    svc = _wire(monkeypatch)
    out = svc.confirm_trade_plan_simulation(7, 11, {})
    assert out["verdict"] == "ok"
    by_key = {c["key"]: c for c in out["checks"]}
    assert set(by_key) == {
        "plan_completeness", "symbol_tradable", "price_sanity", "risk_control", "account_capacity"
    }
    assert all(c["status"] == "pass" for c in out["checks"])
    preview = out["preview"]
    assert preview["est_qty"] == 200.0 and preview["est_cost"] == 20000.0
    assert preview["est_fees"] == pytest.approx(6.0)  # 买入仅佣金 0.0003·无造假最低佣金
    impact = preview["position_impact"]
    assert impact["before_weight"] == pytest.approx(0.10) and impact["after_weight"] == pytest.approx(0.20)
    assert impact["cash_used"] == pytest.approx(20006.0)
    rr = preview["risk_reward"]
    assert rr["potential_gain"] == 3000.0 and rr["potential_loss"] == 1000.0 and rr["rr_ratio"] == 3.0
    assert out["context"] == {"ts_code": "600519.SH", "name": "贵州茅台", "last_price": 100.5, "pct_chg": 1.2}


def test_fail_aggregates_to_block(monkeypatch):
    svc = _wire(monkeypatch, plan={**_PLAN, "direction": ""})
    out = svc.confirm_trade_plan_simulation(7, 11, {})
    assert out["verdict"] == "block"  # 方向缺失 → completeness fail → block


def test_warn_aggregates_to_warn_overweight(monkeypatch):
    heavy = {
        "total_assets": 200000,
        "cash_balance": 100000,
        "positions": [{"ts_code": "600519.SH", "market_value": 50000}],
    }
    svc = _wire(monkeypatch, overview=heavy)
    out = svc.confirm_trade_plan_simulation(7, 11, {})
    by_key = {c["key"]: c for c in out["checks"]}
    assert by_key["risk_control"]["status"] == "warn"  # after 0.35 > 0.20 参考上限
    assert out["verdict"] == "warn"


def test_symbol_tradable_fail_and_limit_warn(monkeypatch):
    svc = _wire(monkeypatch, snapshot={"is_tradable": False, "can_enter": False, "can_exit": False,
                                       "reasons": ["st_stock", "low_adv"]})
    out = svc.confirm_trade_plan_simulation(7, 11, {})
    by_key = {c["key"]: c for c in out["checks"]}
    assert by_key["symbol_tradable"]["status"] == "fail" and "st_stock" in by_key["symbol_tradable"]["message"]
    assert out["verdict"] == "block"

    svc2 = _wire(monkeypatch, snapshot={"is_tradable": True, "can_enter": False, "can_exit": True, "reasons": []})
    out2 = svc2.confirm_trade_plan_simulation(7, 11, {})
    by_key2 = {c["key"]: c for c in out2["checks"]}
    assert by_key2["symbol_tradable"]["status"] == "fail"  # BUY 遇涨停封板必须阻断
    assert out2["verdict"] == "block"


def test_price_sanity_direction_contradiction_and_deviation(monkeypatch):
    svc = _wire(monkeypatch)
    out = svc.confirm_trade_plan_simulation(7, 11, {"price": "90"})  # BUY:stop95 > price90 → 关系矛盾
    by_key = {c["key"]: c for c in out["checks"]}
    assert by_key["price_sanity"]["status"] == "fail" and out["verdict"] == "block"

    out2 = svc.confirm_trade_plan_simulation(7, 11, {"price": "112", "stop_loss_price": "95", "take_profit_price": "150"})
    by_key2 = {c["key"]: c for c in out2["checks"]}
    assert by_key2["price_sanity"]["status"] == "warn"  # 112 vs 现价 100.5 偏离 >10%


def test_missing_stop_target_warns_not_blocks(monkeypatch):
    svc = _wire(monkeypatch, plan={**_PLAN, "stop_loss_price": None, "take_profit_price": None})
    out = svc.confirm_trade_plan_simulation(7, 11, {})
    by_key = {c["key"]: c for c in out["checks"]}
    assert by_key["plan_completeness"]["status"] == "warn" and out["verdict"] == "warn"
    rr = out["preview"]["risk_reward"]
    assert rr["potential_gain"] is None and rr["potential_loss"] is None and rr["rr_ratio"] is None  # 弱约束 null


def test_zero_plan_price_with_missing_bounds_blocks_without_zero_cost_preview(monkeypatch):
    plan = {
        **_PLAN,
        "plan_price": 0,
        "stop_loss_price": None,
        "take_profit_price": None,
    }
    svc = _wire(monkeypatch, plan=plan)

    out = svc.confirm_trade_plan_simulation(7, 11, {})
    by_key = {item["key"]: item for item in out["checks"]}

    assert by_key["plan_completeness"]["status"] == "fail"
    assert "委托价必须为正数" in by_key["plan_completeness"]["message"]
    assert by_key["account_capacity"]["status"] == "fail"
    assert out["verdict"] == "block"
    assert out["preview"]["est_cost"] is None
    assert out["preview"]["est_fees"] is None
    assert out["preview"]["position_impact"]["cash_used"] is None
    assert out["preview"]["risk_reward"] == {
        "potential_gain": None,
        "potential_loss": None,
        "rr_ratio": None,
    }


@pytest.mark.parametrize(
    ("overrides", "invalid_label"),
    [
        ({"plan_price": -1}, "委托价"),
        ({"stop_loss_price": 0}, "止损价"),
        ({"take_profit_price": 0}, "目标价"),
    ],
)
def test_non_positive_stored_execution_prices_fail_completeness(monkeypatch, overrides, invalid_label):
    svc = _wire(monkeypatch, plan={**_PLAN, **overrides})

    out = svc.confirm_trade_plan_simulation(7, 11, {})
    by_key = {item["key"]: item for item in out["checks"]}

    assert by_key["plan_completeness"]["status"] == "fail"
    assert f"{invalid_label}必须为正数" in by_key["plan_completeness"]["message"]
    assert out["verdict"] == "block"
    if invalid_label == "委托价":
        assert out["preview"]["est_cost"] is None
        assert out["preview"]["est_fees"] is None
        assert out["preview"]["position_impact"]["cash_used"] is None
        assert out["preview"]["risk_reward"] == {
            "potential_gain": None,
            "potential_loss": None,
            "rr_ratio": None,
        }


# ─────────────── 展示行情弱降级，账户/可交易性硬阻断 ───────────────


def test_null_weak_constraints_no_account_no_quote(monkeypatch):
    svc = _wire(monkeypatch, overview=None, quote="down")
    out = svc.confirm_trade_plan_simulation(7, 11, {})
    assert out["context"]["last_price"] is None and out["context"]["pct_chg"] is None
    impact = out["preview"]["position_impact"]
    assert impact == {"before_weight": None, "after_weight": None, "cash_used": None}
    by_key = {c["key"]: c for c in out["checks"]}
    assert "risk_control" not in by_key  # 契约:算不出则略(不造 pass 不阻断)
    assert by_key["account_capacity"]["status"] == "fail"
    assert out["verdict"] == "block"  # 展示行情可 null，但账户硬事实不得 fail-open


def test_sell_direction_fees_and_signs(monkeypatch):
    plan = {**_PLAN, "direction": "SELL", "plan_price": "100", "stop_loss_price": "105", "take_profit_price": "90"}
    svc = _wire(monkeypatch, plan=plan)
    out = svc.confirm_trade_plan_simulation(7, 11, {})
    preview = out["preview"]
    assert preview["est_fees"] == pytest.approx(20000 * (0.0003 + 0.0005))  # 卖出=佣金+印花税
    assert preview["position_impact"]["cash_used"] < 0  # 卖出=现金回笼(负占用)
    rr = preview["risk_reward"]
    assert rr["potential_gain"] == 2000.0 and rr["potential_loss"] == 1000.0  # SELL 方向符号取反
    by_key = {c["key"]: c for c in out["checks"]}
    assert by_key["price_sanity"]["status"] == "pass"  # SELL:目标90 < 价100 < 止损105 合法


# ────────────── 四方向单一语义矩阵 ──────────────


@pytest.mark.parametrize(
    ("direction", "stop", "target", "expected_fees", "expected_after", "expected_cash", "gain", "loss"),
    [
        ("BUY", "95", "115", 6.0, 0.20, 20006.0, 3000.0, 1000.0),
        ("ADD", "95", "115", 6.0, 0.20, 20006.0, 3000.0, 1000.0),
        ("SELL", "105", "90", 16.0, 0.0, -19984.0, 2000.0, 1000.0),
        ("REDUCE", "105", "90", 16.0, 0.0, -19984.0, 2000.0, 1000.0),
    ],
)
def test_four_direction_matrix(
    monkeypatch, direction, stop, target, expected_fees, expected_after, expected_cash, gain, loss
):
    plan = {
        **_PLAN,
        "direction": direction,
        "stop_loss_price": stop,
        "take_profit_price": target,
    }
    svc = _wire(monkeypatch, plan=plan)

    out = svc.confirm_trade_plan_simulation(7, 11, {})

    by_key = {item["key"]: item for item in out["checks"]}
    assert out["verdict"] == "ok"
    assert by_key["plan_completeness"]["status"] == "pass"
    assert by_key["symbol_tradable"]["status"] == "pass"
    assert by_key["price_sanity"]["status"] == "pass"
    assert by_key["account_capacity"]["status"] == "pass"
    assert out["preview"]["est_fees"] == pytest.approx(expected_fees)
    assert out["preview"]["position_impact"] == {
        "before_weight": pytest.approx(0.10),
        "after_weight": pytest.approx(expected_after),
        "cash_used": pytest.approx(expected_cash),
    }
    assert out["preview"]["risk_reward"] == {
        "potential_gain": pytest.approx(gain),
        "potential_loss": pytest.approx(loss),
        "rr_ratio": pytest.approx(gain / loss),
    }


@pytest.mark.parametrize(
    ("cash_balance", "expected_status", "message_part"),
    [
        (20006, "pass", "足额"),
        (20005.99, "fail", "不足"),
        (0, "fail", "不足"),
        (None, "fail", "缺失"),
    ],
)
@pytest.mark.parametrize("direction", ["BUY", "ADD"])
def test_entry_cash_capacity_including_legitimate_zero(
    monkeypatch, direction, cash_balance, expected_status, message_part
):
    overview = {**_OVERVIEW, "cash_balance": cash_balance}
    svc = _wire(monkeypatch, plan={**_PLAN, "direction": direction}, overview=overview)

    out = svc.confirm_trade_plan_simulation(7, 11, {})
    capacity = {item["key"]: item for item in out["checks"]}["account_capacity"]

    assert capacity["status"] == expected_status
    assert message_part in capacity["message"]
    assert out["verdict"] == ("ok" if expected_status == "pass" else "block")


@pytest.mark.parametrize("direction", ["SELL", "REDUCE"])
@pytest.mark.parametrize(
    ("available", "expected_status", "message_part"),
    [(200, "pass", "足额"), (199, "fail", "不足"), (0, "fail", "不足"), (None, "fail", "缺失")],
)
def test_exit_uses_available_quantity_not_total_quantity(
    monkeypatch, direction, available, expected_status, message_part
):
    position = {"ts_code": "600519.SH", "quantity": 1000, "market_value": 100000}
    if available is not None:
        position["available_quantity"] = available
    plan = {
        **_PLAN,
        "direction": direction,
        "stop_loss_price": "105",
        "take_profit_price": "90",
    }
    svc = _wire(monkeypatch, plan=plan, positions=[position])

    out = svc.confirm_trade_plan_simulation(7, 11, {})
    capacity = {item["key"]: item for item in out["checks"]}["account_capacity"]

    assert capacity["status"] == expected_status
    assert message_part in capacity["message"]
    assert out["verdict"] == ("ok" if expected_status == "pass" else "block")


def test_oversell_preview_is_not_silently_clamped_to_zero(monkeypatch):
    plan = {**_PLAN, "direction": "SELL", "stop_loss_price": "105", "take_profit_price": "90"}
    overview = {
        **_OVERVIEW,
        "positions": [{"ts_code": "600519.SH", "market_value": 10000}],
    }
    positions = [{"ts_code": "600519.SH", "quantity": 1000, "available_quantity": 100}]
    svc = _wire(monkeypatch, plan=plan, overview=overview, positions=positions)

    out = svc.confirm_trade_plan_simulation(7, 11, {})

    assert out["preview"]["position_impact"]["after_weight"] == pytest.approx(-0.05)
    assert {item["key"]: item for item in out["checks"]}["account_capacity"]["status"] == "fail"
    assert out["verdict"] == "block"


# ────────────── 硬事实 fail-closed 与读取预算 ──────────────


@pytest.mark.parametrize(
    "snapshot",
    [
        RuntimeError("provider down"),
        None,
        {},
        {"is_tradable": False, "can_enter": True, "can_exit": True, "reasons": []},
        {"is_tradable": True, "can_enter": None, "can_exit": True, "reasons": []},
    ],
)
def test_symbol_tradable_unknown_or_false_always_blocks(monkeypatch, snapshot):
    svc = _wire(monkeypatch, snapshot=snapshot)

    out = svc.confirm_trade_plan_simulation(7, 11, {})
    tradable = {item["key"]: item for item in out["checks"]}["symbol_tradable"]

    assert tradable["status"] == "fail"
    assert out["verdict"] == "block"


@pytest.mark.parametrize(
    ("direction", "snapshot"),
    [
        ("BUY", {"is_tradable": True, "can_enter": False, "can_exit": True}),
        ("ADD", {"is_tradable": True, "can_enter": False, "can_exit": True}),
        ("SELL", {"is_tradable": True, "can_enter": True, "can_exit": False}),
        ("REDUCE", {"is_tradable": True, "can_enter": True, "can_exit": False}),
    ],
)
def test_limit_gate_is_directional_and_blocks(monkeypatch, direction, snapshot):
    prices = (
        {"stop_loss_price": "95", "take_profit_price": "115"}
        if direction in {"BUY", "ADD"}
        else {"stop_loss_price": "105", "take_profit_price": "90"}
    )
    svc = _wire(monkeypatch, plan={**_PLAN, **prices, "direction": direction}, snapshot=snapshot)

    out = svc.confirm_trade_plan_simulation(7, 11, {})

    assert {item["key"]: item for item in out["checks"]}["symbol_tradable"]["status"] == "fail"
    assert out["verdict"] == "block"


@pytest.mark.parametrize(
    ("overview", "positions"),
    [
        (RuntimeError("overview down"), _POSITIONS),
        (_OVERVIEW, RuntimeError("positions down")),
        (None, _POSITIONS),
    ],
)
def test_account_read_failures_block(monkeypatch, overview, positions):
    svc = _wire(monkeypatch, overview=overview, positions=positions)

    out = svc.confirm_trade_plan_simulation(7, 11, {})

    assert {item["key"]: item for item in out["checks"]}["account_capacity"]["status"] == "fail"
    assert out["verdict"] == "block"


def test_missing_account_and_unestimable_quantity_block(monkeypatch):
    calls = Counter()
    svc = _wire(monkeypatch, plan={**_PLAN, "account_id": None}, calls=calls)
    missing_account = svc.confirm_trade_plan_simulation(7, 11, {})
    assert {item["key"]: item for item in missing_account["checks"]}["account_capacity"]["status"] == "fail"
    assert calls["overview"] == 0 and calls["positions"] == 0

    svc = _wire(
        monkeypatch,
        plan={**_PLAN, "position_shares": None, "position_pct": None},
    )
    no_quantity = svc.confirm_trade_plan_simulation(7, 11, {})
    assert {item["key"]: item for item in no_quantity["checks"]}["account_capacity"]["status"] == "fail"
    assert no_quantity["verdict"] == "block"


def test_quote_display_can_degrade_without_weakening_hard_checks(monkeypatch):
    svc = _wire(monkeypatch, quote="down")

    out = svc.confirm_trade_plan_simulation(7, 11, {})

    assert out["context"]["last_price"] is None
    assert out["context"]["pct_chg"] is None
    by_key = {item["key"]: item for item in out["checks"]}
    assert by_key["symbol_tradable"]["status"] == "pass"
    assert by_key["account_capacity"]["status"] == "pass"
    assert out["verdict"] == "ok"


def test_each_dependency_called_at_most_once_and_no_database_write_path(monkeypatch):
    calls = Counter()
    svc = _wire(monkeypatch, calls=calls)

    svc.confirm_trade_plan_simulation(7, 11, {})

    assert calls == Counter({"plan": 1, "quotes": 1, "snapshot": 1, "overview": 1, "positions": 1})
    source = inspect.getsource(svc)
    for needle in ("INSERT INTO", "UPDATE trade", "DELETE FROM", "session_scope"):
        assert needle not in source


def test_http_success_envelope_and_additive_account_capacity(monkeypatch):
    import src.api.decision_journal_routes as routes
    import src.services.ops.trade_plan_confirm_service as svc

    simulated = {
        "simulated": True,
        "verdict": "ok",
        "checks": [{"key": "account_capacity", "label": "账户容量", "status": "pass", "message": "ok"}],
        "context": {"ts_code": "600519.SH", "name": None, "last_price": None, "pct_chg": None},
        "preview": {},
        "plan_id": 11,
    }
    monkeypatch.setattr(svc, "confirm_trade_plan_simulation", lambda *args, **kwargs: simulated)

    response = routes.confirm_trade_plan_api(
        11,
        routes.TradePlanConfirmRequest(simulate=True, execute=False),
        SimpleNamespace(id=7),  # type: ignore[arg-type]
    )

    assert response == {
        "success": True,
        "message": "trade plan confirm simulated",
        "data": simulated,
    }
