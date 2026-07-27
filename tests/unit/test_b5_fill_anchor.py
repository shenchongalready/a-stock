"""B5-FILL-ANCHOR · FILLED plan 双锚 payload(不切锚)+ 三口径(同终点/slippage 正=损/存量不回填)。无真库。"""
from __future__ import annotations

import pytest

import src.services.trade_plan_review_service as svc

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _stub_adj_factor(monkeypatch):
    # 修复车F(FA3-BT-1 ④·2026-07-11):fill 锚收益基复权给 _fill_anchor_extra 新增
    # _adj_factor_on_or_before(fetch_one 真库读);本文件测试全为纯算直调 → 桩 None=回落 raw
    # (修前口径·原断言值全不变);复权径断言在 test_formula_f_backtest_adj ④。
    monkeypatch.setattr(svc, "_adj_factor_on_or_before", lambda ts, d: None)


_BAR_T1 = {"trade_date": "2026-06-23", "close": 105.0, "high": 106, "low": 104}


def _filled_plan(**over):
    return {
        "id": 11, "user_id": 7, "ts_code": "600519.SH", "stock_name": None, "direction": "BUY",
        "plan_price": 100.0, "position_shares": None, "created_at": "2026-06-20 10:00:00",
        "status": "FILLED", "filled_at": "2026-06-21 09:35:00", "filled_price": 102.0,
        **over,
    }


# ─────────────── 双锚 payload:decision_ret=simulated · fill_ret/slippage 符号方向 ───────────────
def test_filled_plan_dual_anchor_payload_buy():
    extra = svc._fill_anchor_extra(_filled_plan(), bar=_BAR_T1, decision_anchor=100.0, anchor_source="plan")
    assert extra["eval_anchor"] == "plan+fill"
    assert extra["fill_ret"] == round((105.0 - 102.0) / 102.0, 6)  # 口径一:同评估终点、filled_price 锚
    assert extra["slippage"] == round((102.0 - 100.0) / 100.0, 6)  # 口径二:BUY 买贵 → 正=损
    assert extra["filled_price"] == 102.0 and extra["filled_at"] == "2026-06-21"


def test_filled_plan_sell_direction_signs():
    plan = _filled_plan(direction="SELL", filled_price=98.0)  # SELL:卖便宜(98<计划 100)=损
    extra = svc._fill_anchor_extra(plan, bar=_BAR_T1, decision_anchor=100.0, anchor_source="plan")
    assert extra["fill_ret"] == round((105.0 - 98.0) / 98.0 * -1.0, 6)  # SELL 方向系数 −1
    assert extra["slippage"] == round((98.0 - 100.0) / 100.0 * -1.0, 6) and extra["slippage"] > 0  # 正=损恒成立


def test_decision_ret_in_extra_equals_simulated(monkeypatch):
    # 端到端:FILLED plan 的 REVIEW_T1 payload 顶层 decision_ret == UPDATE 存的 simulated_return_ratio;不切锚
    def fake_fetch_all(sql, params):
        if "FROM trade_plans" in sql:
            return [_filled_plan()]
        return [_BAR_T1]

    monkeypatch.setattr(svc, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: None)  # horizon 未评
    updates: list = []
    produced: list = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: updates.append(params))
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: produced.append(kw) or {"created": True})
    svc.evaluate_tn_for_plans()
    extra = produced[0]["extra"]
    assert extra["decision_ret"] == 0.05 and updates[0]["ratio"] == 0.05  # decision 仍 primary·写 simulated 口径
    assert extra["eval_anchor"] == "plan+fill" and extra["fill_ret"] is not None  # 不翻倍行·同条 payload 增维


# ─────────────── 口径一边缘:filled_at 晚于该 horizon 评估终点 → fill_ret=null 不硬算 ───────────────
def test_fill_after_horizon_end_yields_null():
    plan = _filled_plan(filled_at="2026-06-24 09:31:00")  # 晚于 T+1 终点 2026-06-23
    extra = svc._fill_anchor_extra(plan, bar=_BAR_T1, decision_anchor=100.0, anchor_source="plan")
    assert extra["fill_ret"] is None  # 不硬算
    assert extra["slippage"] is not None  # 静态执行损耗照给(与 horizon 无关)


# ─────────────── 口径三:非 FILLED 无 fill 块;plan_price 空 slippage=null ───────────────
def test_non_filled_plan_no_fill_block():
    assert svc._fill_anchor_extra(_filled_plan(status="ACTIVE"), bar=_BAR_T1, decision_anchor=100.0, anchor_source="plan") is None
    assert svc._fill_anchor_extra(_filled_plan(filled_price=None), bar=_BAR_T1, decision_anchor=100.0, anchor_source="plan") is None


def test_close_fallback_anchor_slippage_null():
    extra = svc._fill_anchor_extra(_filled_plan(plan_price=None), bar=_BAR_T1, decision_anchor=99.0, anchor_source="close")
    assert extra["slippage"] is None and extra["fill_ret"] is not None  # 无计划价基准不硬算 slippage


def test_legacy_rows_not_backfilled(monkeypatch):
    # 存量已评 REVIEW 行(行存在)→ 整个 horizon 跳过、payload 不回填(下 horizon 自然带)
    monkeypatch.setattr(svc, "fetch_all", lambda sql, params: [_filled_plan()] if "trade_plans" in sql else [_BAR_T1])
    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: {"x": 1})  # 全 horizon 已评
    monkeypatch.setattr(svc, "execute", lambda *a, **k: (_ for _ in ()).throw(AssertionError("存量不回填")))
    monkeypatch.setattr(svc, "produce_review_due", lambda **kw: (_ for _ in ()).throw(AssertionError("存量不重产")))
    out = svc.evaluate_tn_for_plans()
    assert out["created"] == 0
