"""account_rebalance_service — adapter map / action / HOLD band / TCA / capacity-defer / DE-FAB.

Optimizer real-DB end-to-end + target-weight sanity is the Codex gate (B-型). These cover the wire
logic: optimizer result → frontend rebalanceSchema (rows × 100 + Chinese action + 0.5% HOLD band,
tca[] label/value/unit, capacity=null deferred, off-benchmark held → 清仓, low-confidence note,
DE-FAB empty-state).
"""
from __future__ import annotations

from datetime import date

import pytest

from src.services.account import account_rebalance_service as ars

pytestmark = pytest.mark.unit


def _result(targets, *, tca_components=None, total_cost=None, active=None, missing=None,
            binding=None, feasibility=None, provenance=None, as_of=None):
    r: dict = {"target_weights": [{"ts_code": c, "previous_weight": p, "weight": w} for c, p, w in targets]}
    if tca_components is not None:
        r["tca_estimate"] = {"components": tca_components, "total_cost": total_cost, "confidence": "low"}
    if active is not None:
        r["active_exposure"] = active
    if missing is not None:
        r["missing"] = missing
    if binding is not None:
        r["binding_constraints"] = binding
    if feasibility is not None:
        r["feasibility"] = feasibility
    if provenance is not None:
        r["provenance"] = provenance
    if as_of is not None:
        r["as_of"] = as_of
    return r


def test_adapter_rows_percent_action_and_hold_band():
    result = _result(
        [
            ("600519.SH", 0.268, 0.20),   # diff -6.8% → 减持
            ("300750.SZ", 0.089, 0.12),   # diff +3.1% → 加仓
            ("601012.SH", 0.017, 0.0),    # target 0 → 清仓
            ("000001.SZ", 0.050, 0.052),  # diff +0.2% < 0.5% band → 维持
        ],
        tca_components={"explicit_fee": 320, "spread": 1180, "market_impact": 2640},
        total_cost=4140,
    )
    out = ars.adapt_rebalance_report(result, held={})
    assert out["available"] is True
    rows = {r["ts_code"]: r for r in out["rows"]}
    assert rows["600519.SH"]["current_weight"] == 26.8 and rows["600519.SH"]["target_weight"] == 20.0
    assert rows["600519.SH"]["diff"] == pytest.approx(-6.8) and rows["600519.SH"]["action"] == "减持"
    assert rows["300750.SZ"]["action"] == "加仓"
    assert rows["601012.SH"]["action"] == "清仓"
    assert rows["000001.SZ"]["action"] == "维持"  # 0.2% < 0.5% HOLD band → not traded
    # capacity deferred (缺口③), never fabricated
    assert out["capacity"] is None
    # tca[] = label/value/unit rows + 合计
    tca = {t["label"]: t for t in out["tca"]}
    assert tca["佣金"] == {"label": "佣金", "value": 320, "unit": "元"}
    assert tca["价差成本"]["value"] == 1180 and tca["冲击成本"]["value"] == 2640
    assert tca["合计"]["value"] == 4140


def test_adapter_off_benchmark_held_liquidated():
    # a held stock not in the optimizer (benchmark) universe → honest 清仓 row, not silently dropped
    result = _result([("600519.SH", 0.20, 0.18)])
    out = ars.adapt_rebalance_report(result, held={"688981.SH": 0.10, "600519.SH": 0.20})
    rows = {r["ts_code"]: r for r in out["rows"]}
    assert rows["688981.SH"]["action"] == "清仓"
    assert rows["688981.SH"]["current_weight"] == 10.0 and rows["688981.SH"]["target_weight"] == 0.0
    # 清仓 row labelled "universe 约束、非看空" (not a bearish call); in-universe row carries no such note
    assert rows["688981.SH"]["note"] == ars._OFF_BENCHMARK_NOTE and "非看空" in rows["688981.SH"]["note"]
    assert rows["600519.SH"]["note"] is None


def test_diagnose_unavailable_turnover_actionable():
    # infeasible + concentrated (gap ≫ turnover_max) → actionable note: why + 当前换手 vs 上限 + 怎么办
    result = _result(
        [],
        feasibility={"infeasible_reasons": [{"constraint": "turnover", "required_slack": 0.3}]},
        provenance={"risk_forecast_date": "2026-06-16", "decision_as_of": "2026-06-26"},
        as_of="2026-06-26",
    )
    out = ars.adapt_rebalance_report(result, held={}, gap_turnover=0.90, turnover_max=0.20)
    assert out["available"] is False
    assert "turnover_max" in out["note"] and "90.0%" in out["note"] and "20.0%" in out["note"]
    assert "一步到位" in out["note"] and "分批" in out["note"]
    # provenance fields surfaced even on the unavailable path
    assert out["as_of"] == "2026-06-26" and out["risk_model_date"] == "2026-06-16"


def test_diagnose_unavailable_missing_data():
    # data insufficiency is distinct from infeasibility — names the missing block, not a turnover story
    out = ars.adapt_rebalance_report(
        _result([], missing={"missing_factor_covariance": {}}), held={}, gap_turnover=0.1, turnover_max=0.20,
    )
    assert out["available"] is False
    assert "数据不足" in out["note"] and "missing_factor_covariance" in out["note"]
    assert "turnover_max" not in out["note"]


def test_provenance_rm_date_lag_surfaced():
    # RM data lags the decision date → honest provenance in both the note and the structured field
    result = _result(
        [("600519.SH", 0.20, 0.18)],
        provenance={"risk_forecast_date": "2026-06-16", "decision_as_of": "2026-06-26"},
        as_of="2026-06-26",
    )
    out = ars.adapt_rebalance_report(result, held={})
    assert out["as_of"] == "2026-06-26" and out["risk_model_date"] == "2026-06-16"
    assert "风险模型数据截至 2026-06-16" in out["note"] and "决策日 2026-06-26" in out["note"]


def test_binding_note_when_turnover_caps_at_optimal():
    # available:true but turnover binds → light hint (集中账户可放宽一步到位)
    result = _result([("600519.SH", 0.20, 0.40)], binding=["turnover"])
    out = ars.adapt_rebalance_report(result, held={}, turnover_max=0.20)
    assert out["available"] is True and "换手已触上限" in out["note"] and "20.0%" in out["note"]


def test_adapter_low_confidence_note_when_use_alpha():
    out = ars.adapt_rebalance_report(_result([("600519.SH", 0.2, 0.18)]), held={}, low_confidence=True)
    assert "未验 alpha" in out["note"] and "低置信" in out["note"]


def test_adapter_unavailable_when_no_targets():
    out = ars.adapt_rebalance_report({"target_weights": [], "missing": {"missing_factor_covariance": {}}}, held={})
    assert out["available"] is False and out["rows"] == [] and out["tca"] == []
    assert out["capacity"] is None and "不可用" in out["note"]


def test_empty_helper_de_fab():
    out = ars._empty("optimizer: boom")
    assert out["available"] is False and out["rows"] == [] and out["tca"] == []
    assert out["capacity"] is None and "boom" in out["note"]


def test_action_classification():
    assert ars._action(0.20, 0.0, -0.20) == "清仓"     # target ~0 & held → 清仓
    assert ars._action(0.05, 0.052, 0.002) == "维持"   # |diff| 0.2% < 0.5%
    assert ars._action(0.05, 0.06, 0.01) == "加仓"     # +1% > 0.5%
    assert ars._action(0.06, 0.05, -0.01) == "减持"
    assert ars._action(0.0, 0.05, 0.05) == "加仓"      # new buy (current 0, target>0 → not 清仓)


def test_active_exposure_scalar_and_dict_forms():
    out = ars._active_exposure({"industry": {
        "食品饮料": 0.118,  # scalar active
        "电力设备": {"weight": 0.24, "benchmark_weight": 0.064, "active": 0.176},  # dict
    }})
    by = {r["industry"]: r for r in out}
    assert by["食品饮料"]["active"] == pytest.approx(11.8) and by["食品饮料"]["weight"] is None
    assert by["电力设备"]["weight"] == pytest.approx(24.0) and by["电力设备"]["active"] == pytest.approx(17.6)


def test_account_rebalance_passes_real_total_assets_as_aum(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    decision = date(2026, 7, 17)
    monkeypatch.setattr(ars._STORE, "latest_synced_market_date", lambda: decision)
    monkeypatch.setattr(
        ars,
        "account_holdings_allocation",
        lambda **_kwargs: {"weights": {"000001.SZ": 0.10}, "total_assets": 1_000_000.0},
    )
    monkeypatch.setattr(ars, "benchmark_weights", lambda *_args: {"000001.SZ": 1.0})

    def fake_optimize(**kwargs):
        captured.update(kwargs)
        return _result([("000001.SZ", 0.10, 0.20)], as_of=decision.isoformat())

    monkeypatch.setattr(ars, "optimize_portfolio_as_of", fake_optimize)
    monkeypatch.setattr(ars, "attach_tca_estimate", lambda result: result)

    out = ars.account_rebalance_report(user_id=7, account_id=9)

    assert captured["aum"] == 1_000_000.0
    assert out["available"] is True
    assert out["rows"][0]["diff"] == pytest.approx(10.0)
