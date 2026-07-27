from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)

WorkflowState = dict[str, Any]
NodeFn = Callable[[WorkflowState], WorkflowState]


def run_workflow(
    *,
    nodes: list[tuple[str, NodeFn]],
    init_state: WorkflowState,
    output_builder: Callable[[WorkflowState], dict[str, Any]],
    idempotency_gate: Callable[[], dict[str, Any] | None] | None = None,
    degrade_policy: str = "resilient",
    save_node_name: str | None = None,
    logger_label: str = "workflow",
) -> dict[str, Any]:
    """Generic node-pipeline workflow engine (CONSOLIDATE-001 P4b).

    Extracted verbatim from stock_analysis/runner.run_stock_analysis_workflow. The
    shared skeleton is: optional idempotency gate (early return) → state init → a
    ``for name, node in nodes`` loop that runs each node and records a trace, with
    failure handling driven by ``degrade_policy`` → ``output_builder(state)``. The
    workflow-specific pieces — the nodes (business + their own honest degradation),
    the idempotency business key, the save node + its quality gate, and the output
    shape — are all injected, never branched in (same lesson as P3's process_batch).

    ``degrade_policy`` wraps the two run-loop failure facets the audited workflows
    actually use (P4a mapping); a third would become a DegradePolicy struct, not a
    new flag:
    - ``"resilient"`` (stock_analysis): after a node, pop ``state["_degraded_nodes"][name]``
      and trace it as ``ok=False`` if the node self-reported a graceful degrade;
      on exception, trace ``ok=False`` and — unless this is the ``save_node_name`` —
      append ``{node, reason}`` to ``state["missing"]`` and ``continue`` (partial,
      never abort). The save node re-raises (a persistence failure is fatal).
    - ``"fast_fail"`` (premarket, folds in P4c): no ``_degraded_nodes`` check; any
      node exception traces ``ok=False`` then re-raises.

    DE-FABRICATION (red line): this loop only *accounts* for degradation (trace /
    missing / _degraded_nodes); the honest degradation itself (empty / None /
    UNKNOWN / DEGRADED, never fabricated) lives in the injected nodes and is left
    untouched. The save quality gate (assess_required_datasets → grade) is likewise
    inside the injected save node.
    """
    if degrade_policy not in ("resilient", "fast_fail"):
        raise NotImplementedError(f"degrade_policy={degrade_policy!r} not supported")

    if idempotency_gate is not None:
        early = idempotency_gate()
        if early is not None:
            return early

    state: WorkflowState = init_state
    state.setdefault("trace", [])
    for name, node in nodes:
        logger.info("%s run node=%s", logger_label, name)
        try:
            state = node(state)
            if degrade_policy == "resilient":
                degraded_reason = (state.get("_degraded_nodes") or {}).pop(name, None)
                if degraded_reason:
                    state["trace"].append({"node": name, "ok": False, "error": str(degraded_reason)})
                else:
                    state["trace"].append({"node": name, "ok": True})
            else:
                state["trace"].append({"node": name, "ok": True})
        except Exception as exc:
            logger.exception("%s node=%s failed", logger_label, name)
            state["trace"].append({"node": name, "ok": False, "error": str(exc)})
            if degrade_policy == "resilient" and name != save_node_name:
                state.setdefault("missing", []).append({"node": name, "reason": str(exc)[:200]})
                continue
            raise
    return output_builder(state)
