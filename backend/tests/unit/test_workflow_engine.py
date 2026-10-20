"""Differential + degrade bench for the run_workflow engine (CONSOLIDATE-001 P4b).

The degrade differential is the crux: a verbatim copy of the pre-refactor
stock_analysis/runner resilient loop runs side-by-side with run_workflow on the same
fake nodes, and we assert ① normal output/trace == ② a node that self-reports
_degraded_nodes traces ok=False == ③ a raising non-save node → missing + continue ==
④ a raising save node → re-raise == ⑤ idempotency short-circuit == — plus that
degraded outputs stay honest (None/empty, never fabricated) and that fast_fail
re-raises on any node exception.
"""
from __future__ import annotations

from typing import Any

import pytest

from src.workflows.engine import run_workflow

pytestmark = pytest.mark.unit


# --- fake nodes: pure, mutate the passed state, record execution into state["ran"] ---
def _ok(name):
    def node(state):
        state.setdefault("ran", []).append(name)
        state[f"field_{name}"] = f"value-{name}"
        return state
    return node


def _degrade(name, reason):
    def node(state):
        state.setdefault("ran", []).append(name)
        state[f"field_{name}"] = None  # honest empty — NOT a fabricated value
        state.setdefault("_degraded_nodes", {})[name] = reason
        return state
    return node


def _raise(name, exc):
    def node(state):
        state.setdefault("ran", []).append(name)
        raise exc
    return node


def _output(state):
    return {
        "ran": state.get("ran"),
        "trace": state["trace"],
        "missing": state.get("missing"),
        **{k: v for k, v in state.items() if k.startswith("field_")},
    }


def _orig_resilient_loop(*, nodes, init_state, idempotency_gate, output_builder, save_name):
    """Verbatim pre-refactor stock_analysis/runner resilient loop."""
    if idempotency_gate is not None:
        early = idempotency_gate()
        if early is not None:
            return early
    state = init_state
    state.setdefault("trace", [])
    for name, node in nodes:
        try:
            state = node(state)
            degraded_reason = (state.get("_degraded_nodes") or {}).pop(name, None)
            if degraded_reason:
                state["trace"].append({"node": name, "ok": False, "error": str(degraded_reason)})
            else:
                state["trace"].append({"node": name, "ok": True})
        except Exception as exc:  # noqa: BLE001
            state["trace"].append({"node": name, "ok": False, "error": str(exc)})
            if name != save_name:
                state.setdefault("missing", []).append({"node": name, "reason": str(exc)[:200]})
                continue
            raise
    return output_builder(state)


def _fresh(extra=None):
    return {"trace": [], **(extra or {})}


def _both(nodes, *, idempotency_gate=None, save_name="Save"):
    """Run the verbatim original and run_workflow on identical fresh state, return (old, new)."""
    old = _orig_resilient_loop(
        nodes=nodes, init_state=_fresh(), idempotency_gate=idempotency_gate,
        output_builder=_output, save_name=save_name,
    )
    new = run_workflow(
        nodes=nodes, init_state=_fresh(), idempotency_gate=idempotency_gate,
        output_builder=_output, degrade_policy="resilient", save_node_name=save_name,
    )
    return old, new


def test_normal_path_matches_original():
    nodes = [("A", _ok("A")), ("B", _ok("B")), ("Save", _ok("Save"))]
    old, new = _both(nodes)
    assert new == old
    assert [t["ok"] for t in new["trace"]] == [True, True, True]
    assert new["missing"] is None


def test_degraded_node_traces_not_ok_and_stays_honest():
    nodes = [("A", _ok("A")), ("B", _degrade("B", "data unavailable")), ("Save", _ok("Save"))]
    old, new = _both(nodes)
    assert new == old
    b_trace = next(t for t in new["trace"] if t["node"] == "B")
    assert b_trace["ok"] is False and b_trace["error"] == "data unavailable"
    assert new["field_B"] is None          # honest empty, NOT fabricated
    assert new["missing"] is None          # a self-reported degrade is not a missing/exception


def test_raising_non_save_node_records_missing_and_continues():
    nodes = [("A", _ok("A")), ("B", _raise("B", ValueError("boom"))), ("C", _ok("C")), ("Save", _ok("Save"))]
    old, new = _both(nodes)
    assert new == old
    assert new["ran"] == ["A", "B", "C", "Save"]          # continued past B
    assert new["missing"] == [{"node": "B", "reason": "boom"}]
    b_trace = next(t for t in new["trace"] if t["node"] == "B")
    assert b_trace["ok"] is False and "boom" in b_trace["error"]


def test_raising_save_node_reraises_like_original():
    nodes = [("A", _ok("A")), ("Save", _raise("Save", RuntimeError("save failed")))]
    with pytest.raises(RuntimeError, match="save failed"):
        _orig_resilient_loop(nodes=nodes, init_state=_fresh(), idempotency_gate=None, output_builder=_output, save_name="Save")
    with pytest.raises(RuntimeError, match="save failed"):
        run_workflow(nodes=nodes, init_state=_fresh(), output_builder=_output, degrade_policy="resilient", save_node_name="Save")


def test_idempotency_gate_short_circuits():
    early = {"report": "cached", "trace": [{"node": "IdempotencyGate", "ok": True}]}
    nodes = [("A", _ok("A")), ("Save", _ok("Save"))]
    old, new = _both(nodes, idempotency_gate=lambda: dict(early))
    assert new == old == early
    assert new.get("ran") is None          # nodes never ran


def test_fast_fail_reraises_on_any_node_and_skips_missing():
    nodes = [("A", _ok("A")), ("B", _raise("B", ValueError("nope"))), ("C", _ok("C"))]
    with pytest.raises(ValueError, match="nope"):
        run_workflow(nodes=nodes, init_state=_fresh(), output_builder=_output, degrade_policy="fast_fail")


def test_fast_fail_ignores_degraded_nodes_marker():
    # fast_fail does not pop _degraded_nodes; a self-degraded node still traces ok=True
    nodes = [("A", _ok("A")), ("B", _degrade("B", "x")), ("C", _ok("C"))]
    out = run_workflow(nodes=nodes, init_state=_fresh(), output_builder=_output, degrade_policy="fast_fail")
    assert [t["ok"] for t in out["trace"]] == [True, True, True]


def test_unsupported_degrade_policy_raises():
    with pytest.raises(NotImplementedError):
        run_workflow(nodes=[], init_state=_fresh(), output_builder=_output, degrade_policy="replan")
