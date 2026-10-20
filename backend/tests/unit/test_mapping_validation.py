"""C-2 · 三补丁(②共享统计/③n=事件数+horizon+insufficient+未成熟/④只降不升+幂等)+1a 超额对齐
+ C-0a ⑥ DEMOTED→status 回写。无真库。(原 ⑥ sync 自然键 upsert 测试随 sync_mappings_to_db
退役删除——C-0a 后 yaml→DB 通道只剩迁移 086,语义测试见 test_mapping_snapshot.py。)"""
from __future__ import annotations

import json

import pytest

import src.services.mapping_validation_service as mv

pytestmark = pytest.mark.unit


# ─────────────── 1a 超额对齐(纯函数·同 base/eval 日·缺基准跳过) ───────────────
def test_excess_alignment_and_skip_missing_benchmark():
    raw = [
        {"event_id": "E1", "horizon_days": 1, "return_pct": 5.0, "base_trade_date": "2026-06-20", "eval_trade_date": "2026-06-23", "impact_direction": "positive"},
        {"event_id": "E2", "horizon_days": 1, "return_pct": 3.0, "base_trade_date": "2026-06-24", "eval_trade_date": "2026-06-25", "impact_direction": "positive"},  # eval 日指数缺
        {"event_id": "E3", "horizon_days": 1, "return_pct": 2.0, "base_trade_date": None, "eval_trade_date": None, "impact_direction": "positive"},  # metadata 缺对齐日期
    ]
    index_closes = {"2026-06-20": 4000.0, "2026-06-23": 4080.0, "2026-06-24": 4100.0}  # 06-25 缺
    by_horizon, skipped = mv.build_excess_samples(raw, index_closes)
    assert skipped == 2  # E2(指数缺)+E3(日期缺)→ 诚实跳过·不混绝对收益
    assert len(by_horizon[1]) == 1
    assert by_horizon[1][0]["excess"] == round(5.0 - ((4080.0 / 4000.0 - 1) * 100), 3)  # 5.0−2.0=3.0·同窗同口径


def test_excess_dedups_same_event_horizon():
    raw = [
        {"event_id": "E1", "horizon_days": 1, "return_pct": 5.0, "base_trade_date": "2026-06-20", "eval_trade_date": "2026-06-23", "impact_direction": "positive"},
        {"event_id": "E1", "horizon_days": 1, "return_pct": 5.0, "base_trade_date": "2026-06-20", "eval_trade_date": "2026-06-23", "impact_direction": "positive"},  # 重复行
        {"event_id": "E1", "horizon_days": 3, "return_pct": 7.0, "base_trade_date": "2026-06-20", "eval_trade_date": "2026-06-25", "impact_direction": "positive"},
    ]
    closes = {"2026-06-20": 4000.0, "2026-06-23": 4080.0, "2026-06-25": 4120.0}
    by_horizon, _ = mv.build_excess_samples(raw, closes)
    assert len(by_horizon[1]) == 1 and len(by_horizon[3]) == 1  # ③a 同事件同 horizon 只一点;horizon 不混


# ─────────────── ③ 统计:n=事件数/n<5 insufficient/window_not_matured/定点 t·一致率 ───────────────
def _samples(n, excess=2.0, direction="positive"):
    return [{"event_id": f"E{i}", "excess": excess + (i % 3) * 0.5, "impact_direction": direction} for i in range(n)]


def test_stats_insufficient_below_min_samples():
    out = mv.compute_horizon_stats(_samples(4), sibling_has_samples=True)
    assert out["verdict"] == "insufficient" and out["t"] is None and out["n"] == 4  # n<5 不出 t(防假显著)


def test_stats_window_not_matured_vs_insufficient():
    matured = mv.compute_horizon_stats([], sibling_has_samples=True)
    assert matured["verdict"] == "window_not_matured"  # 有事件但该 horizon 未成熟 → 自然排除·非缺口
    empty = mv.compute_horizon_stats([], sibling_has_samples=False)
    assert empty["verdict"] == "insufficient"  # 两 horizon 都空=事件少


def test_stats_significant_fixed_point():
    samples = [
        {"event_id": "E1", "excess": 2.0, "impact_direction": "positive"},
        {"event_id": "E2", "excess": 3.0, "impact_direction": "positive"},
        {"event_id": "E3", "excess": 2.5, "impact_direction": "positive"},
        {"event_id": "E4", "excess": 1.5, "impact_direction": "positive"},
        {"event_id": "E5", "excess": 3.5, "impact_direction": "positive"},
    ]
    out = mv.compute_horizon_stats(samples, sibling_has_samples=True)
    # mean=2.5, std=sqrt(0.625)≈0.7906, t=2.5/(0.7906/sqrt(5))≈7.071
    assert out["n"] == 5 and out["mean_ret"] == 2.5 and out["t"] == 7.071
    assert out["consistency"] == 1.0 and out["verdict"] == "validated" and out["benchmark"] == "csi300"


def test_stats_consistency_gate_blocks():
    samples = [
        {"event_id": f"E{i}", "excess": 2.0 + i * 0.1, "impact_direction": "negative"} for i in range(5)
    ]  # 全正超额但 impact_direction=negative → 一致率 0
    out = mv.compute_horizon_stats(samples, sibling_has_samples=True)
    assert out["consistency"] == 0.0 and out["verdict"] == "not_significant"  # |t| 高也过不了一致率门


# ─────────────── ④ 判定:只降不升/同窗幂等/floor→DEMOTED ───────────────
def _stats(verdict):
    return {"T+1": {"n": 6, "verdict": verdict}, "T+3": {"n": 6, "verdict": verdict}}


def test_decide_validated_keeps_no_upgrade():
    s, overall = mv.decide_strength(0.7, _stats("validated"), prev_decay_key=None, new_decay_key="k1")
    assert s == 0.7 and overall == "validated"  # 只降不升·正显著不加分(上调权留 C-1)


def test_decide_decay_and_same_window_idempotent():
    s1, o1 = mv.decide_strength(0.7, _stats("not_significant"), prev_decay_key=None, new_decay_key="k1")
    assert s1 == 0.56 and o1 == "not_significant"  # ×0.8
    s2, o2 = mv.decide_strength(s1, _stats("not_significant"), prev_decay_key="k1", new_decay_key="k1")
    assert s2 == 0.56  # 同窗重跑 → no-op(防 ×0.64)
    s3, _ = mv.decide_strength(s1, _stats("not_significant"), prev_decay_key="k1", new_decay_key="k2")
    assert s3 == round(0.56 * 0.8, 4)  # 新窗(新事件进窗)→ 允许再衰减


def test_decide_floor_demoted_not_deleted():
    s, overall = mv.decide_strength(0.35, _stats("not_significant"), prev_decay_key=None, new_decay_key="k1")
    assert s == 0.3 and overall == "DEMOTED"  # 0.35×0.8=0.28≤0.3 → 钳地板+DEMOTED(不硬删留痕)


def test_decide_insufficient_no_penalty():
    s, overall = mv.decide_strength(0.7, _stats("insufficient"), prev_decay_key=None, new_decay_key="k1")
    assert s == 0.7 and overall == "insufficient"  # 无据不罚


# ─────────────── ② 共享统计:同 (topic,ts_code) 多行(不同 node)一次算·同 stats ───────────────
def test_shared_stats_per_topic_tscode(monkeypatch):
    sample_calls: list = []
    monkeypatch.setattr(mv, "_mapping_event_samples", lambda topic, ts, **kw: sample_calls.append((topic, ts)) or [])
    monkeypatch.setattr(mv, "_index_closes", lambda dates: {})
    writes: list = []

    def fake_fetch_all(sql, params):
        return [
            {"id": "ai:芯片:600519.SH", "topic": "ai", "ts_code": "600519.SH", "relation_strength": 0.7, "validation_stats": None},
            {"id": "ai:算力:600519.SH", "topic": "ai", "ts_code": "600519.SH", "relation_strength": 0.6, "validation_stats": None},  # 同 (topic,ts)·不同 node
        ]

    monkeypatch.setattr(mv, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(mv, "execute", lambda sql, params: writes.append(params))
    out = mv.validate_all_mappings(window_days=365)
    assert sample_calls == [("ai", "600519.SH")]  # ② 样本只构建一次(node 间无独立样本)
    assert len(writes) == 2  # 两行各自回写
    stats_a = json.loads(writes[0]["stats"])
    stats_b = json.loads(writes[1]["stats"])
    assert stats_a["T+1"] == stats_b["T+1"] and stats_a["_decay_key"] == stats_b["_decay_key"]  # 共享同 stats
    assert out["mappings"] == 2


# ─────────────── C-0a ⑥ DEMOTED 接 status:回写仅 DEMOTED 落 status·其余保持 ───────────────
def _wire_validate(monkeypatch, *, strength, raw_samples):
    monkeypatch.setattr(mv, "_mapping_event_samples", lambda topic, ts, **kw: raw_samples)
    monkeypatch.setattr(mv, "_index_closes", lambda dates: {"2026-06-20": 4000.0, "2026-06-23": 4000.0})  # 指数无涨跌 → 超额=return_pct
    monkeypatch.setattr(
        mv, "fetch_all",
        lambda sql, params: [{"id": "ai:芯片:600519.SH", "topic": "ai", "ts_code": "600519.SH", "relation_strength": strength, "validation_stats": None}],
    )
    writes: list = []
    monkeypatch.setattr(mv, "execute", lambda sql, params: writes.append((sql, params)))
    return writes


def _raw(event_id, ret):
    return {"event_id": event_id, "horizon_days": 1, "return_pct": ret, "base_trade_date": "2026-06-20", "eval_trade_date": "2026-06-23", "impact_direction": "positive"}


def test_demoted_writes_status_column(monkeypatch):
    # 5 事件超额近零 → not_significant → 0.35×0.8=0.28≤0.3 → 钳 0.3+DEMOTED → status 落 'DEMOTED'
    writes = _wire_validate(monkeypatch, strength=0.35, raw_samples=[_raw(f"E{i}", [0.1, -0.1, 0.1, -0.1, 0.0][i]) for i in range(5)])
    out = mv.validate_all_mappings(window_days=365)
    assert out["demoted"] == 1
    sql, params = writes[0]
    assert "status = CASE WHEN :overall = 'DEMOTED' THEN 'DEMOTED' ELSE status END" in sql  # 仅 DEMOTED 落·其余保持(不动 MANUAL_LEGACY ACTIVE)
    assert params["overall"] == "DEMOTED" and params["strength"] == 0.3
    assert json.loads(params["stats"])["verdict_overall"] == "DEMOTED"


def test_non_demoted_keeps_status_untouched(monkeypatch):
    # 样本不足(n<5)→ insufficient:参数 overall≠DEMOTED → CASE 走 ELSE status(结构上不可能误降)
    writes = _wire_validate(monkeypatch, strength=0.7, raw_samples=[_raw("E1", 2.0)])
    mv.validate_all_mappings(window_days=365)
    _, params = writes[0]
    assert params["overall"] == "insufficient" and params["strength"] == 0.7  # 无据不罚·status 不动