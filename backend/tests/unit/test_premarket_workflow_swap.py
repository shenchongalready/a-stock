"""Faithful-double for the premarket fast_fail loop-swap (CONSOLIDATE-001 P4c).

The actual run_premarket_workflow shell (nodes + find_existing monkeypatched to fakes)
runs side-by-side with a verbatim copy of the pre-refactor premarket function. Asserts
① normal 11-key output + trace == ④ idempotency short-circuit == ⑤ a node's persisted
report reaches output ==. The fast_fail purity (the Q1 nuance: NO _degraded_nodes check,
NO missing ledger — any node exception traces ok=False then re-raises) is pinned via
run_workflow directly so the trace is observable on raise.
"""
from __future__ import annotations

from typing import Any

import pytest

from src.workflows import premarket_workflow as pmw
from src.workflows.engine import run_workflow

pytestmark = pytest.mark.unit


def _ok(name, **sets):
    def node(state):
        state.setdefault("ran", []).append(name)
        state.update(sets)
        return state
    return node


def _raise(name, exc):
    def node(state):
        state.setdefault("ran", []).append(name)
        raise exc
    return node


def _degrade(name, reason):
    def node(state):
        state.setdefault("ran", []).append(name)
        state.setdefault("_degraded_nodes", {})[name] = reason
        return state
    return node


def _orig_premarket_run(*, portfolio_id, account_id, family_id, user_id, llm_profile_id, model, skip_llm,
                        skip_notify, notify_channels, trade_date, nodes, find_existing):
    """Verbatim pre-refactor run_premarket_workflow (idempotency + init + fast-fail loop + output)."""
    effective_trade_date = trade_date or "2026-06-24"
    existing_report = find_existing(
        report_type="premarket", subject_ts_code=None, trade_date=effective_trade_date,
        user_id=user_id, account_id=account_id, portfolio_id=portfolio_id,
    )
    if existing_report is not None:
        return {
            "portfolio_id": portfolio_id, "account_id": account_id, "report": existing_report,
            "summary": None, "global_market": None, "risks": None, "strong_stocks": None,
            "llm_meta": None, "llm_profile_id": llm_profile_id, "notifications": [],
            "trace": [{"node": "IdempotencyGate", "ok": True}],
        }
    state = {
        "portfolio_id": portfolio_id, "account_id": account_id, "family_id": family_id, "user_id": user_id,
        "llm_profile_id": llm_profile_id, "model": model, "skip_llm": skip_llm, "skip_notify": skip_notify,
        "notify_channels": notify_channels, "trade_date": effective_trade_date, "trace": [],
    }
    for name, node in nodes:
        try:
            state = node(state)
            state["trace"].append({"node": name, "ok": True})
        except Exception as exc:  # noqa: BLE001
            state["trace"].append({"node": name, "ok": False, "error": str(exc)})
            raise
    return {
        "portfolio_id": portfolio_id, "account_id": account_id, "report": state.get("report"),
        "summary": state.get("portfolio_summary"), "global_market": state.get("global_market"),
        "risks": state.get("risks"), "strong_stocks": state.get("strong_stocks"),
        # K-5(2026-07-09)加键——本复刻是「壳等价」基线非输出键集冻结,随真实现 output_builder 同步
        # SF-3(2026-07-10)加键 hot_attribution_meta——同上随真实现同步
        "hot_attribution_meta": state.get("hot_attribution_meta"),
        "sector_digests": state.get("sector_digests"), "sector_digest_meta": state.get("sector_digest_meta"),
        "llm_meta": state.get("llm_meta"), "llm_profile_id": state.get("llm_profile_id"),
        "notifications": state.get("notifications"), "trace": state["trace"],
    }


_ARGS = dict(portfolio_id=7, account_id=3, family_id=1, user_id=2, llm_profile_id=9, model="m",
             skip_llm=False, skip_notify=True, notify_channels=None, trade_date="2026-06-24")


def _fake_nodes():
    return [
        ("LoadPortfolioNode", _ok("LoadPortfolioNode")),
        ("AnalyzePortfolioNode", _ok("AnalyzePortfolioNode", portfolio_summary={"mv": 100})),
        ("AnalyzeGlobalMarketNode", _ok("AnalyzeGlobalMarketNode", global_market={"tone": "UNKNOWN"})),
        ("AssessRiskNode", _ok("AssessRiskNode", risks=["r1"], strong_stocks=[])),
        ("GenerateReportNode", _ok("GenerateReportNode", llm_meta={"ok": True})),
        ("PersistReportNode", _ok("PersistReportNode", report={"id": 55})),
        ("NotifyNode", _ok("NotifyNode", notifications=[{"ch": "email"}])),
    ]


def test_normal_path_and_persist_match_original(monkeypatch):
    nodes = _fake_nodes()
    monkeypatch.setattr(pmw, "PREMARKET_NODES", nodes)
    monkeypatch.setattr(pmw, "find_existing_report_by_business_key", lambda **kw: None)
    new = pmw.run_premarket_workflow(**_ARGS)
    old = _orig_premarket_run(**_ARGS, nodes=nodes, find_existing=lambda **kw: None)
    assert new == old
    assert new["report"] == {"id": 55}                       # ⑤ persisted report reaches output
    assert new["summary"] == {"mv": 100} and new["global_market"] == {"tone": "UNKNOWN"}
    assert [t["ok"] for t in new["trace"]] == [True] * 7
    assert "missing" not in new                              # fast_fail: no missing in output


def test_idempotency_short_circuit_matches_original(monkeypatch):
    cached = {"id": 99, "report_type": "premarket"}
    nodes = _fake_nodes()
    monkeypatch.setattr(pmw, "PREMARKET_NODES", nodes)
    monkeypatch.setattr(pmw, "find_existing_report_by_business_key", lambda **kw: cached)
    new = pmw.run_premarket_workflow(**_ARGS)
    old = _orig_premarket_run(**_ARGS, nodes=nodes, find_existing=lambda **kw: cached)
    assert new == old
    assert new["report"] is cached and new["summary"] is None
    assert new["trace"] == [{"node": "IdempotencyGate", "ok": True}]


def test_node_failure_reraises_at_same_point_as_original(monkeypatch):
    nodes = [("A", _ok("A")), ("B", _raise("B", ValueError("boom"))), ("C", _ok("C"))]
    monkeypatch.setattr(pmw, "PREMARKET_NODES", nodes)
    monkeypatch.setattr(pmw, "find_existing_report_by_business_key", lambda **kw: None)
    with pytest.raises(ValueError, match="boom"):
        pmw.run_premarket_workflow(**_ARGS)
    with pytest.raises(ValueError, match="boom"):
        _orig_premarket_run(**_ARGS, nodes=nodes, find_existing=lambda **kw: None)


def test_fast_fail_purity_trace_no_missing_no_degraded_handling():
    # Q1 nuance pinned: under fast_fail a _degraded_nodes self-report is IGNORED (traces ok=True,
    # unlike resilient), a node exception traces ok=False then re-raises, and there is NO missing.
    state = {"trace": []}
    nodes = [("A", _ok("A")), ("B", _degrade("B", "degraded")), ("C", _raise("C", RuntimeError("stop"))), ("D", _ok("D"))]
    with pytest.raises(RuntimeError, match="stop"):
        run_workflow(nodes=nodes, init_state=state, output_builder=lambda s: s, degrade_policy="fast_fail")
    assert [(t["node"], t["ok"]) for t in state["trace"]] == [("A", True), ("B", True), ("C", False)]
    assert "missing" not in state                            # no missing ledger under fast_fail
    assert state["ran"] == ["A", "B", "C"]                   # D never ran (raised at C)
