from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from src.services.factor.factor_science_admission_helpers import (
    coverage_denominator,
    infer_family,
    is_zoo_family,
    mean,
    one_sided_p_value,
    signed,
    split_for_row,
    weighted_mean,
)


MAIN_HORIZON_DAYS = 20
DEFAULT_FDR_Q = 0.10
DEFAULT_COVERAGE_THRESHOLD = 0.80
DEFAULT_TURNOVER_COST = 0.003
DEFAULT_VALUE_CONFIRMATION_AUDIT = (
    "resources/governance/"
    "factor-science-001-increment-1a-value-confirmation-20260622100302.json"
)
DEFAULT_ADMISSION_REFERENCE_AUDIT = (
    "resources/governance/"
    "factor-science-001-increment-1a-dedup-admission-20260622100218.json"
)
FRAGILE_FACTOR_IDS = frozenset({"gtja191_143", "alpha101_084"})


def apply_factor_science_admission(
    evidence_payload: dict[str, Any] | list[dict[str, Any]],
    *,
    duplicate_audit_path: str = DEFAULT_VALUE_CONFIRMATION_AUDIT,
    fdr_q: float = DEFAULT_FDR_Q,
    coverage_threshold: float = DEFAULT_COVERAGE_THRESHOLD,
    turnover_cost: float = DEFAULT_TURNOVER_COST,
) -> dict[str, Any]:
    rows = _evidence_rows(evidence_payload)
    duplicate_map, duplicate_members = _duplicate_reference(duplicate_audit_path)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    raw_factor_ids: set[str] = set()
    for row in rows:
        factor_id = str(row.get("factor_id") or "").strip()
        if factor_id:
            raw_factor_ids.add(factor_id)
            grouped[duplicate_map.get(factor_id, factor_id)].append(row)

    results = [
        _aggregate_factor(canonical, factor_rows, duplicate_members.get(canonical, [canonical]), turnover_cost)
        for canonical, factor_rows in sorted(grouped.items())
    ]
    _apply_bh_fdr(results, fdr_q)
    for item in results:
        _apply_admission_gates(item, coverage_threshold)

    zoo_results = [item for item in results if is_zoo_family(item.get("family"))]
    composite_results = [item for item in results if item.get("family") == "composite_dimension"]
    return {
        "status": "computed",
        "source": "current_evaluation",
        "drives_observability": True,
        "thresholds": {
            "fdr_q": float(fdr_q),
            "coverage_threshold": float(coverage_threshold),
            "turnover_cost": float(turnover_cost),
            "special_exclusions": sorted(FRAGILE_FACTOR_IDS),
        },
        "summary": _summary(raw_factor_ids, results, duplicate_members, zoo_results, composite_results),
        "results": results,
        "research_alpha_watchlist": [item for item in zoo_results if item.get("admission") == "admit"],
        "composite_dimension_light_gate": composite_results,
    }


def reference_admission_summary(path: str = DEFAULT_ADMISSION_REFERENCE_AUDIT) -> dict[str, Any]:
    audit_path = Path(path)
    if not audit_path.exists():
        return {
            "status": "missing_reference",
            "path": str(audit_path),
            "source": "reference_only",
            "drives_observability": False,
            "zoo_admit": 0,
            "liquidity_light_pass": None,
        }
    payload = json.loads(audit_path.read_text(encoding="utf-8"))
    summary = payload.get("summary") or {}
    composite = payload.get("composite_dimension_light_gate") or []
    liquidity = next((item for item in composite if str(item.get("factor_id") or item.get("factor") or "") == "liquidity"), None)
    return {
        "status": "reference_only",
        "path": str(audit_path),
        "source": "reference_only",
        "drives_observability": False,
        "distinct_factor_count": summary.get("distinct_factor_count"),
        "distinct_zoo_count": summary.get("distinct_zoo_count"),
        "zoo_admit": int(summary.get("zoo_admit") or 0),
        "composite_light_pass": int(summary.get("composite_light_pass") or 0),
        "liquidity_light_pass": bool(liquidity and liquidity.get("admit")),
        "research_alpha_watchlist_count": len(payload.get("research_alpha_watchlist") or []),
    }


def _summary(
    raw_factor_ids: set[str],
    results: list[dict[str, Any]],
    duplicate_members: dict[str, list[str]],
    zoo_results: list[dict[str, Any]],
    composite_results: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "raw_factor_count": len(raw_factor_ids),
        "confirmed_duplicate_clusters": sum(1 for members in duplicate_members.values() if len(members) > 1),
        "dedup_removed_count": max(len(raw_factor_ids) - len(results), 0),
        "distinct_factor_count": len(results),
        "distinct_zoo_count": len(zoo_results),
        "composite_dimension_count": len(composite_results),
        "zoo_admit": sum(1 for item in zoo_results if item.get("admission") == "admit"),
        "zoo_reject": sum(1 for item in zoo_results if item.get("admission") == "reject"),
        "composite_light_pass": sum(1 for item in composite_results if item.get("admission") == "light_pass"),
        "composite_light_fail": sum(1 for item in composite_results if item.get("admission") == "light_fail"),
        "zoo_p_values_tested": sum(1 for item in zoo_results if item.get("p_value") is not None),
        "gate1_bh_fdr_pass_zoo": sum(1 for item in zoo_results if item.get("gate1_bh_fdr") is True),
    }


def _evidence_rows(payload: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("evidence") or []
    else:
        rows = []
    return [dict(row) for row in rows if isinstance(row, dict)]


def _duplicate_reference(path: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    audit_path = Path(path)
    duplicate_map: dict[str, str] = {}
    duplicate_members: dict[str, list[str]] = {}
    if not audit_path.exists():
        return duplicate_map, duplicate_members
    payload = json.loads(audit_path.read_text(encoding="utf-8"))
    clusters = payload.get("confirmed") or payload.get("confirmed_duplicate_clusters") or []
    for cluster in clusters:
        members = [str(member) for member in cluster.get("members", []) if member]
        canonical = str(cluster.get("canonical") or (members[0] if members else "")).strip()
        if not canonical:
            continue
        duplicate_members[canonical] = sorted(set(members or [canonical]))
        for member in duplicate_members[canonical]:
            duplicate_map[member] = canonical
    return duplicate_map, duplicate_members


def _aggregate_factor(canonical: str, rows: list[dict[str, Any]], members: list[str], turnover_cost: float) -> dict[str, Any]:
    measured = [row for row in rows if row.get("status") == "measured" and int(row.get("horizon_days") or MAIN_HORIZON_DAYS) == MAIN_HORIZON_DAYS]
    is_rows = [row for row in measured if split_for_row(row) == "IS"]
    oos_rows = sorted((row for row in measured if split_for_row(row) == "OOS"), key=lambda row: str(row.get("window_end") or ""))
    family = str(next((row.get("family") for row in rows if row.get("family")), infer_family(canonical)))
    is_rank_ic = weighted_mean((row.get("rank_ic"), row.get("samples")) for row in is_rows)
    direction = 1 if is_rank_ic is not None and is_rank_ic >= 0 else -1 if is_rank_ic is not None else None
    adjusted_rank_values = [signed(row.get("rank_ic"), direction) for row in oos_rows]
    adjusted_icir_values = [signed(row.get("icir"), direction) for row in oos_rows]
    adjusted_t_values = [signed(row.get("t_stat_monthly_nonoverlap"), direction) for row in oos_rows]
    adjusted_spreads = [signed(row.get("top_bottom_spread"), direction) for row in oos_rows]
    turnover_mean = mean(row.get("avg_monthly_turnover_top_quintile") for row in oos_rows)
    spread_mean = mean(value for value in adjusted_spreads if value is not None)
    samples_total = sum(int(row.get("samples") or 0) for row in oos_rows)
    denominator_total = coverage_denominator(oos_rows)
    coverage = samples_total / denominator_total if denominator_total and denominator_total > 0 else None
    cost_adjusted_spread = spread_mean - turnover_mean * turnover_cost if spread_mean is not None and turnover_mean is not None else None
    last_three = [value for value in adjusted_rank_values[-3:] if value is not None]
    t_stat = mean(value for value in adjusted_t_values if value is not None)
    adjusted_icir = mean(value for value in adjusted_icir_values if value is not None)
    return {
        "factor_id": canonical,
        "family": family,
        "is_measured_windows": len(is_rows),
        "oos_measured_windows": len(oos_rows),
        "is_rank_ic_mean": is_rank_ic,
        "oos_rank_ic_mean": weighted_mean((row.get("rank_ic"), row.get("samples")) for row in oos_rows),
        "direction": direction,
        "oos_direction_adjusted_rank_ic_mean": mean(value for value in adjusted_rank_values if value is not None),
        "oos_direction_adjusted_icir": adjusted_icir,
        "oos_t_stat_one_sided": t_stat,
        "p_value": one_sided_p_value(t_stat),
        "q_value": None,
        "oos_positive_windows": sum(1 for value in adjusted_rank_values if value is not None and value > 0),
        "oos_positive_window_ratio": sum(1 for value in adjusted_rank_values if value is not None and value > 0) / len(oos_rows) if oos_rows else None,
        "oos_turnover_mean": turnover_mean,
        "oos_spread_mean": spread_mean,
        "cost_adjusted_spread": cost_adjusted_spread,
        "oos_coverage": coverage,
        "oos_samples_total": samples_total,
        "oos_tradable_denominator": denominator_total,
        "dedup_members": sorted(set(members)),
        "dedup_canonical": canonical,
        "dedup_removed_members": sorted(set(members) - {canonical}),
        "gate2_is_oos_sign": direction is not None and adjusted_icir is not None and adjusted_icir > 0,
        "gate3_rolling_2_of_3": len(last_three) >= 3 and sum(1 for value in last_three if value > 0) >= 2,
        "gate4_turnover_cost": cost_adjusted_spread is not None and cost_adjusted_spread > 0,
        "gate5_coverage": coverage is not None and coverage >= DEFAULT_COVERAGE_THRESHOLD,
        "gate6_special_exclusion": canonical not in FRAGILE_FACTOR_IDS,
    }


def _apply_bh_fdr(results: list[dict[str, Any]], fdr_q: float) -> None:
    ordered = sorted(
        (item for item in results if is_zoo_family(item.get("family")) and item.get("p_value") is not None),
        key=lambda item: float(item["p_value"]),
    )
    running_q = 1.0
    for rank, item in reversed(list(enumerate(ordered, start=1))):
        running_q = min(running_q, float(item["p_value"]) * len(ordered) / rank)
        item["q_value"] = running_q
        item["gate1_bh_fdr"] = running_q <= float(fdr_q)
    for item in results:
        item.setdefault("gate1_bh_fdr", None)


def _apply_admission_gates(item: dict[str, Any], coverage_threshold: float) -> None:
    item["gate5_coverage"] = item.get("oos_coverage") is not None and float(item["oos_coverage"]) >= float(coverage_threshold)
    if item.get("family") == "composite_dimension":
        gates = ("gate2_is_oos_sign", "gate3_rolling_2_of_3", "gate4_turnover_cost", "gate5_coverage", "gate6_special_exclusion")
        item["admission"] = "light_pass" if all(item.get(gate) is True for gate in gates) else "light_fail"
    else:
        gates = ("gate1_bh_fdr", "gate2_is_oos_sign", "gate3_rolling_2_of_3", "gate4_turnover_cost", "gate5_coverage", "gate6_special_exclusion")
        item["admission"] = "admit" if all(item.get(gate) is True for gate in gates) else "reject"
    item["reason"] = "" if item["admission"] in {"admit", "light_pass"} else ";".join(_failure_reasons(item))


def _failure_reasons(item: dict[str, Any]) -> Iterable[str]:
    if item.get("gate1_bh_fdr") is False:
        yield "gate1_fdr_q>0.1"
    if item.get("gate2_is_oos_sign") is not True:
        yield "gate2_missing_or_wrong_oos_direction"
    if item.get("gate3_rolling_2_of_3") is not True:
        yield "gate3_rolling_less_than_2_of_3_oos_windows_same_sign"
    if item.get("gate4_turnover_cost") is not True:
        yield "gate4_cost_adjusted_spread<=0_or_missing"
    if item.get("gate5_coverage") is not True:
        yield "gate5_coverage_below_threshold_or_missing"
    if item.get("gate6_special_exclusion") is not True:
        yield "gate6_special_exclusion"
