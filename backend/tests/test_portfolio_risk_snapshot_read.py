"""PM-3b 子项2:组合风险因子层批读快照——等价 + 新鲜度行为测。

沙箱无 live DB:DB 集成（实际表批读)+ latency 欠 staging。此处证不需 DB 的命门:
① 等价——doc 批读路径的组合输出 == per-position live(fall-back)路径,逐字节（doc==live → 同提取 → 同风险);
② 新鲜度（fresh/stale/缺仓 fall-back + fallback_count）。
"""
from __future__ import annotations

from datetime import date

import src.services.portfolio.portfolio_risk_service as prs

_FACTOR_KEYS = prs.FACTOR_KEYS


def _snapshot(ts_code: str, composite: float = 71.9) -> dict:
    return {
        "ts_code": ts_code,
        "factor_date": "2026-06-11",
        "composite_score": composite,
        "composite_direction": "POSITIVE",
        "factors": [{"key": k, "score": 30.0 + i * 5} for i, k in enumerate(_FACTOR_KEYS)],
        "summary": {"missing": [], "missing_actions": [], "missing_diagnostics": {}},
    }


def _overview() -> dict:
    return {
        "account_id": 1, "scope": "account", "total_market_value": 100000.0, "total_assets": 100000.0,
        "current_cash": 0.0, "current_cash_ratio": 0.0, "current_equity_ratio": 1.0,
        "industry_exposure": [], "top1_weight": 0.6, "top3_weight": 1.0, "hhi": 0.52,
        "positions": [
            {"ts_code": "000001.SZ", "weight": 0.6, "stock_name": "A", "industry": "Bank", "market_value": 60000.0},
            {"ts_code": "600519.SH", "weight": 0.4, "stock_name": "B", "industry": "Drink", "market_value": 40000.0},
        ],
    }


def _patch_common(monkeypatch) -> None:
    monkeypatch.setattr(prs, "compute_market_regime", lambda: {"dynamic_weights": {}, "market_phase": "sideways", "style_tilts": []})
    monkeypatch.setattr(prs, "latest_factor_data_date", lambda: date(2026, 6, 11))
    monkeypatch.setattr(prs, "enqueue_factor_snapshot_refresh", lambda c, d: {"status": "queued"})
    # 单股 live(fall-back)返回与 doc 同一 snapshot —— 证 doc==live → 提取一致
    monkeypatch.setattr(prs, "compute_factor_snapshot", lambda ts_code, persist=True: _snapshot(ts_code))


def test_portfolio_risk_doc_batch_equals_live_fallback(monkeypatch) -> None:
    """命门:全 doc 批读路径 vs 全 fall-back live 路径,组合输出逐字节相等(仅 fallback_count 设计差)。"""
    _patch_common(monkeypatch)
    ov = _overview()

    # A:无 doc → 全 fall-back live(persist=False)
    monkeypatch.setattr(prs, "read_latest_factor_snapshot_documents", lambda codes: {})
    out_live = prs.analyze_portfolio_risk_exposure(overview=_overview())

    # B:全 doc 命中(document == 同 snapshot,data_as_of = latest)
    docs = {p["ts_code"]: {"document": _snapshot(p["ts_code"]), "data_as_of": date(2026, 6, 11), "factor_date": date(2026, 6, 11)}
            for p in ov["positions"]}
    monkeypatch.setattr(prs, "read_latest_factor_snapshot_documents", lambda codes: docs)
    out_doc = prs.analyze_portfolio_risk_exposure(overview=_overview())

    # fallback_count 设计差(A=2 全 fall-back / B=0 全命中);其余风险字段逐字节同
    assert out_live["factor_snapshot_fallback_count"] == 2
    assert out_doc["factor_snapshot_fallback_count"] == 0
    for k in ("factor_exposure", "style_exposure", "factor_budget", "stress_tests", "risk_flags",
              "position_factor_details", "concentration", "risk_drivers", "data_as_of", "freshness"):
        assert out_live[k] == out_doc[k], f"字段 {k} 两路不等"
    # 新鲜度:两路皆 fresh(fall-back 用最新数据 live)、data_as_of 同
    assert out_doc["freshness"] == "fresh" and out_doc["data_as_of"] == "2026-06-11"


def test_portfolio_risk_freshness_stale_when_doc_behind(monkeypatch) -> None:
    """新鲜度 stale:某仓 doc data_as_of < latest 且 fall-back live 也只到旧日 → 组合 min as_of < latest。"""
    _patch_common(monkeypatch)
    # latest = 6-12;一仓 doc 停 6-10(fresh 判定 False → fall-back),fall-back live 也算到 6-10
    monkeypatch.setattr(prs, "latest_factor_data_date", lambda: date(2026, 6, 12))
    monkeypatch.setattr(prs, "compute_factor_snapshot",
                        lambda ts_code, persist=True: {**_snapshot(ts_code), "factor_date": "2026-06-10"})
    monkeypatch.setattr(prs, "read_latest_factor_snapshot_documents", lambda codes: {})
    out = prs.analyze_portfolio_risk_exposure(overview=_overview())
    assert out["freshness"] == "stale"  # min as_of 6-10 < latest 6-12,不伪装新鲜
    assert out["data_as_of"] == "2026-06-10" and out["latest_data_date"] == "2026-06-12"
    assert out["factor_snapshot_fallback_count"] == 2


def test_portfolio_risk_missing_position_falls_back_and_enqueues(monkeypatch) -> None:
    """缺仓:doc 缺 → fall-back 单股 live(persist=False 纯读)+ 异步刷,组合仍完整。"""
    _patch_common(monkeypatch)
    enq: list = []
    monkeypatch.setattr(prs, "enqueue_factor_snapshot_refresh", lambda c, d: enq.append(c) or {"status": "queued"})
    persist_flags: list = []
    monkeypatch.setattr(prs, "compute_factor_snapshot",
                        lambda ts_code, persist=True: persist_flags.append(persist) or _snapshot(ts_code))
    # 只有第一仓有 doc,第二仓缺 → fall-back
    docs = {"000001.SZ": {"document": _snapshot("000001.SZ"), "data_as_of": date(2026, 6, 11), "factor_date": date(2026, 6, 11)}}
    monkeypatch.setattr(prs, "read_latest_factor_snapshot_documents", lambda codes: docs)
    out = prs.analyze_portfolio_risk_exposure(overview=_overview())
    assert out["factor_snapshot_fallback_count"] == 1  # 仅缺仓 fall-back
    assert enq == ["600519.SH"]  # 缺仓异步刷
    assert persist_flags == [False]  # fall-back 纯读(persist=False)
    assert len(out["position_factor_details"]) == 2  # 组合仍完整(2 仓都有)
