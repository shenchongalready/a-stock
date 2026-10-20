"""PA-perf ③-1 · regime hoist —— compute_factor_snapshot 接受循环外预取的 market_regime。

批量调用方（recompute_factor_snapshots_for_universe）循环外算一次 regime 传入，省 per-stock
compute_market_regime() 的 5000 次 Redis 往返+反序列化。命门=数值等价:传入值 == 自算值（regime 按
latest_trade_date 单值、全股同），照 event_global_context 榜样同构 hoist。
"""
from __future__ import annotations

import pytest

from src.services.factor import factor_service
from src.services.data_sync import data_backfill_execution_service as dbes

pytestmark = pytest.mark.unit


def _ctx() -> dict:
    return {
        "basic": {"name": "测试股", "industry": "软件"},
        "daily_basic": {"pe_ttm": 15.0, "pb": 1.5, "ps_ttm": 2.0, "turnover_rate": 1.2, "volume_ratio": 1.0, "trade_date": "2026-06-26"},
        "quotes": [{"close": 10.0 + i * 0.05, "trade_date": f"2026-05-{(i % 28) + 1:02d}"} for i in range(120)],
        "price_adjustment": {"adjusted": False, "mode": "raw", "adj_factor_samples": [], "missing_factor_count": 0},
        "financial": {},
        "incomes": [],
        "balances": [],
        "cashflows": [],
        "recent_impacts": [],  # 空 → 跳过 event 分支(不触发 event_factor_service 导入/DB)
    }


def _regime(latest: str) -> dict:
    return {
        "dynamic_weights": factor_service.FACTOR_WEIGHTS,
        "latest_trade_date": latest,
        "market_phase": "neutral",
        "market_label": "震荡",
        "style_tilts": {},
        "adjustment_reasons": [],
    }


@pytest.fixture
def _isolate(monkeypatch):
    monkeypatch.setattr(factor_service, "_load_stock_context", lambda ts_code: _ctx())
    monkeypatch.setattr(factor_service, "tradable_snapshot", lambda *a, **k: {"ts_code": "X", "is_tradable": True})
    monkeypatch.setattr(factor_service, "factor_science_predictive_evidence_for_factor", lambda *a, **k: None)
    monkeypatch.setattr(factor_service, "factor_science_predictive_evidence_payload", lambda *a, **k: {})


def test_passed_regime_skips_recompute(monkeypatch, _isolate):
    calls = {"n": 0}

    def spy():
        calls["n"] += 1
        return _regime("2026-06-26")

    monkeypatch.setattr(factor_service, "compute_market_regime", spy)

    snap = factor_service.compute_factor_snapshot("000001.SZ", persist=False, market_regime=_regime("2026-06-25"))

    assert calls["n"] == 0  # hoisted → compute_market_regime 未被调
    assert snap["factor_date"] == "2026-06-25"  # 用传入 regime 的 latest_trade_date
    assert snap["market_regime"]["latest_trade_date"] == "2026-06-25"


def test_missing_regime_falls_back_to_compute(monkeypatch, _isolate):
    calls = {"n": 0}

    def spy():
        calls["n"] += 1
        return _regime("2026-06-26")

    monkeypatch.setattr(factor_service, "compute_market_regime", spy)

    snap = factor_service.compute_factor_snapshot("000001.SZ", persist=False)  # 不传

    assert calls["n"] == 1  # seam 保留:不传 → 每股自算(monkeypatch 仍可拦)
    assert snap["factor_date"] == "2026-06-26"


def test_hoisted_equals_computed(monkeypatch, _isolate):
    # 数值等价:传入与自算同一 regime → 因子值/composite/权重/factor_date 逐一相等
    regime = _regime("2026-06-26")
    monkeypatch.setattr(factor_service, "compute_market_regime", lambda: regime)

    auto = factor_service.compute_factor_snapshot("000001.SZ", persist=False)  # 自算
    hoisted = factor_service.compute_factor_snapshot("000001.SZ", persist=False, market_regime=regime)  # 传入

    assert auto["composite_score"] == hoisted["composite_score"]
    assert auto["factor_date"] == hoisted["factor_date"]
    assert auto["weights"] == hoisted["weights"]
    assert [(f["key"], f["score"]) for f in auto["factors"]] == [(f["key"], f["score"]) for f in hoisted["factors"]]


def test_universe_loop_computes_regime_once_and_passes_to_each(monkeypatch):
    # 循环级:regime 循环外算一次、传给每股的 compute_factor_snapshot(真正的 perf 省点)
    seen_regimes: list = []
    seen_contexts: list = []
    regime_calls = {"n": 0}
    batch_calls = {"n": 0}

    def spy_regime():
        regime_calls["n"] += 1
        return _regime("2026-06-26")

    def fake_snapshot(code, *, include_external, persist, event_global_context, market_regime, stock_context):
        seen_regimes.append(market_regime)
        seen_contexts.append(stock_context)
        return {"factor_date": "2026-06-26", "composite_score": 50.0, "summary": {"missing": []}}

    def fake_run_parallel(codes, *, worker_count, run_one, progress_stage, progress_callback=None, cancel_check=None):
        return [run_one(c) for c in codes]

    def fake_batch(codes):
        batch_calls["n"] += 1
        return {str(c).upper(): {"ctx": str(c).upper()} for c in codes}

    # regime / context_batch 在函数内 lazy import → patch 源模块属性
    import src.services.market.market_regime_service as mrs
    import src.services.event.event_factor_service as efs
    import src.services.factor.factor_parts.context_batch as cb
    monkeypatch.setattr(mrs, "compute_market_regime", spy_regime)
    monkeypatch.setattr(efs, "event_factor_global_context", lambda **k: {"global": {}})
    monkeypatch.setattr(cb, "load_stock_contexts_batch", fake_batch)
    monkeypatch.setattr(dbes, "list_backfill_universe", lambda **k: ["A.SZ", "B.SZ", "C.SH"])
    monkeypatch.setattr(dbes.config_service, "get_system_tushare_parallel_workers", lambda *a, **k: 1)
    monkeypatch.setattr(dbes, "compute_factor_snapshot", fake_snapshot)
    monkeypatch.setattr(dbes, "build_factor_snapshot_rows", lambda snap: [])
    monkeypatch.setattr(dbes, "persist_factor_snapshot_rows", lambda rows, **k: 0)
    monkeypatch.setattr(dbes, "upsert_factor_snapshot_document", lambda **k: None)
    monkeypatch.setattr(dbes, "_run_parallel", fake_run_parallel)

    dbes.recompute_factor_snapshots_for_universe(max_symbols=10)

    assert regime_calls["n"] == 1  # ③-1 regime 循环外只算一次
    assert batch_calls["n"] == 1  # ③-2 context 循环外只批量预取一次
    assert len(seen_regimes) == 3  # 3 只股各拿到 regime
    assert all(r == _regime("2026-06-26") for r in seen_regimes)  # 同一 regime 值
    # ③-2:每股拿到批量预取的自己那份 ctx(按 code.upper() 切片)
    assert seen_contexts == [{"ctx": "A.SZ"}, {"ctx": "B.SZ"}, {"ctx": "C.SH"}]
