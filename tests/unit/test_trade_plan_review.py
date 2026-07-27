"""B-5 · T+N 决策锚评估(标的实际 bar/SELL 取反/锚回退)+ 幂等行存在 + STOP 上一交易日 + 失败域隔离。无真库。"""
from __future__ import annotations

import pytest

import src.services.trade_plan_review_service as svc
import src.services.action_queue_producers as prod

pytestmark = pytest.mark.unit


_PLAN = {
    "id": 11, "user_id": 7, "ts_code": "600519.SH", "stock_name": "贵州茅台",
    "direction": "BUY", "plan_price": 100.0, "position_shares": 200, "created_at": "2026-06-20 10:00:00",
}


def _wire(monkeypatch, *, plans, bars, review_row=None, anchor_close=None):
    """按 SQL 分流 mock:trade_plans 扫描/ts_daily_quotes bars/action_queue 幂等行/锚回退收盘。"""
    def fake_fetch_all(sql, params):
        if "FROM trade_plans" in sql:
            return plans
        if "FROM ts_daily_quotes" in sql:
            return bars
        return []

    def fake_fetch_one(sql, params):
        if "FROM action_queue" in sql:
            return review_row
        if "FROM ts_daily_quotes" in sql:
            return anchor_close
        return None

    monkeypatch.setattr(svc, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(svc, "fetch_one", fake_fetch_one)


# ─────────────── T+N:标的实际 bar(停牌跳过)+ direction + 存最新 horizon ───────────────
def test_tn_uses_stock_bars_and_skips_unreached_horizon(monkeypatch):
    bars = [  # 该标的实际成交 bar 仅 3 根 → T+1/T+3 可评、T+5 未到达(停牌/新 plan 天然跳过)
        {"trade_date": "2026-06-23", "close": 105.0, "high": 106, "low": 104},
        {"trade_date": "2026-06-24", "close": 108.0, "high": 109, "low": 107},
        {"trade_date": "2026-06-25", "close": 95.0, "high": 108, "low": 94},
    ]
    _wire(monkeypatch, plans=[dict(_PLAN)], bars=bars)
    updates: list = []
    produced: list = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: updates.append(params))
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: produced.append(kw) or {"created": True, "source_type": f"REVIEW_{kw['trigger_kind'].upper()}"})

    out = svc.evaluate_tn_for_plans()
    assert out == {"scanned": 1, "created": 2, "failed": 0}  # T1+T3 两条、T5 未到达跳过
    assert [kw["trigger_kind"] for kw in produced] == ["t1", "t3"]
    assert produced[0]["extra"]["eval_price_date"] == "2026-06-23" and produced[0]["extra"]["anchor_price_source"] == "plan"
    assert produced[0]["extra"]["ret"] == 0.05  # (105-100)/100
    assert updates[-1]["ratio"] == -0.05  # 存最新 horizon(T+3:(95-100)/100)
    assert updates[-1]["pnl"] == round(-0.05 * 100.0 * 200, 4)  # ×position notional


def test_sell_direction_inverts_ret():
    assert svc._signed_ret(0.05, "SELL") == -0.05 and svc._signed_ret(0.05, "BUY") == 0.05
    assert svc._signed_ret(-0.02, "sell") == 0.02 and svc._signed_ret(-0.02, None) == -0.02


# ─────────────── 锚回退:plan_price 空 → created_at 当日(≤)收盘 + metadata ───────────────
def test_anchor_falls_back_to_close_with_metadata(monkeypatch):
    plan = {**_PLAN, "plan_price": None}
    bars = [{"trade_date": "2026-06-23", "close": 110.0, "high": 111, "low": 109}]
    _wire(monkeypatch, plans=[plan], bars=bars, anchor_close={"close": 100.0})
    produced: list = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: None)
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: produced.append(kw) or {"created": True})
    svc.evaluate_tn_for_plans()
    assert produced[0]["extra"]["anchor_price_source"] == "close"  # 市价单式决策不溜出评估
    assert produced[0]["extra"]["anchor_price"] == 100.0 and produced[0]["extra"]["ret"] == 0.1


def test_no_anchor_price_skips_honestly(monkeypatch):
    plan = {**_PLAN, "plan_price": None}
    _wire(monkeypatch, plans=[plan], bars=[{"trade_date": "2026-06-23", "close": 1.0, "high": 1, "low": 1}], anchor_close=None)
    monkeypatch.setattr(svc, "execute", lambda sql, params: (_ for _ in ()).throw(AssertionError("无锚不该评")))
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: (_ for _ in ()).throw(AssertionError("无锚不该产")))
    out = svc.evaluate_tn_for_plans()
    assert out["created"] == 0 and out["failed"] == 0  # 无任何 bar 可锚 → 诚实跳过不造值


# ─────────────── 幂等(洞一):行存在(任意 status·resolve 软标记)→ 不重评不重写 ───────────────
def test_idempotent_by_row_existence_even_resolved(monkeypatch):
    _wire(monkeypatch, plans=[dict(_PLAN)], bars=[], review_row={"x": 1})  # 三 horizon 行都在(含 resolved)
    monkeypatch.setattr(svc, "execute", lambda sql, params: (_ for _ in ()).throw(AssertionError("已评不该重写 simulated 值")))
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: (_ for _ in ()).throw(AssertionError("已评不该重产")))
    out = svc.evaluate_tn_for_plans()
    assert out == {"scanned": 1, "created": 0, "failed": 0}


# ─────────────── STOP(洞三):只扫最近一个已完成交易日 + 终身一次 + 范围 ───────────────
def test_stop_scans_last_bar_only_and_hits(monkeypatch):
    cap_sql: list = []
    plan = {**_PLAN, "stop_loss_price": 90.0, "take_profit_price": 120.0}

    def fake_fetch_all(sql, params):
        cap_sql.append(sql)
        return [plan]

    def fake_fetch_one(sql, params):
        cap_sql.append(sql)
        return {"trade_date": "2026-07-04", "high": 95.0, "low": 88.0}  # low 88 ≤ 止损 90 → 触及

    monkeypatch.setattr(svc, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(svc, "fetch_one", fake_fetch_one)
    produced: list = []
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: produced.append(kw) or {"created": True})
    out = svc.scan_stop_triggers()
    assert out == {"scanned": 1, "created": 1, "failed": 0}
    assert "NOT IN ('DRAFT', 'EXPIRED', 'ARCHIVED', 'ABANDONED')" in cap_sql[0]  # 出范围(洞三)
    assert "ORDER BY trade_date DESC" in cap_sql[1] and "LIMIT 1" in cap_sql[1]  # 只上一交易日、非全量历史
    assert produced[0]["trigger_kind"] == "stop" and "止损" in produced[0]["reason"]


def test_stop_lifetime_once_via_do_nothing(monkeypatch):
    plan = {**_PLAN, "stop_loss_price": 90.0, "take_profit_price": None}
    monkeypatch.setattr(svc, "fetch_all", lambda sql, params: [plan])
    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: {"trade_date": "2026-07-04", "high": 91.0, "low": 85.0})
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: {"created": False})  # (user,REVIEW_STOP,plan) 已有 → DO NOTHING
    out = svc.scan_stop_triggers()
    assert out["created"] == 0  # 终身一次、不重复


# ─────────────── 失败域隔离(补丁②):STOP 挂不拖死 T{N};recommendations 并入 ───────────────
def test_legs_isolated_and_recommendations_included(monkeypatch):
    monkeypatch.setattr(svc, "scan_expired_trade_plans", lambda **kw: {"scanned": 2, "created": 1})
    monkeypatch.setattr(svc, "evaluate_tn_for_plans", lambda **kw: {"scanned": 3, "created": 2, "failed": 0})
    monkeypatch.setattr(svc, "scan_stop_triggers", lambda **kw: (_ for _ in ()).throw(RuntimeError("行情缺口")))
    rec_calls: list = []
    import src.services.ops.recommendation_service as rec

    monkeypatch.setattr(rec, "evaluate_recommendations", lambda **kw: rec_calls.append(kw) or {"evaluated": 4})
    out = svc.scan_plan_reviews()
    assert out["tn"] == {"scanned": 3, "created": 2, "failed": 0}  # STOP 挂了、T{N} 不受影响
    assert out["stop"]["failed_leg"] is True and "行情缺口" in out["stop"]["error"]
    assert out["expired"]["created"] == 1
    assert out["recommendations"] == {"evaluated": 4} and rec_calls == [{"only_due": True}]  # ⑤ 并入


# ─────────────── producer extra 折 payload(B-5 加法·不破 B-3) ───────────────
def test_produce_review_due_extra_merged_into_payload(monkeypatch):
    cap: list = []
    monkeypatch.setattr(prod, "enqueue_action", lambda **kw: cap.append(kw) or {"id": 1})
    prod.produce_review_due(
        user_id=7, trade_plan_id=11, ts_code="600519.SH", trigger_kind="t3", reason="T+3",
        extra={"eval_anchor": "plan", "eval_price_date": "2026-06-25"},
    )
    payload = cap[0]["payload"]
    assert payload["trade_plan_id"] == 11 and payload["eval_anchor"] == "plan" and payload["eval_price_date"] == "2026-06-25"
    # 不传 extra 行为不变(B-3 契约)
    cap.clear()
    prod.produce_review_due(user_id=7, trade_plan_id=11, ts_code="600519.SH", trigger_kind="expired", reason="r")
    assert cap[0]["payload"] == {"trade_plan_id": 11, "reason": "r"}
