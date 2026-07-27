"""Per-account rebalance advisory (validate-before-build ruled, B-型).

Wires the PIT optimizer (``optimize_portfolio_as_of``) to a per-account endpoint and adapts its
output + TCA estimate to the frontend ``rebalanceSchema``. Default = no-alpha min-tracking-error
(pure risk, honest — no alpha claim); ``use_alpha=True`` tilts by composite_score (an UNVALIDATED
research prior → the whole report is marked low-confidence). Capacity (缺口③) is deferred → ``null``
(the frontend renders its placeholder; not fabricated). Advisory-only, never an execution order.

Universe命门: the optimizer takes ``codes = benchmark ∩ alpha ∩ previous``; an empty ``alpha`` →
empty universe → insufficient. So pure-risk passes ``alpha = {code: 0.0}`` over the universe (NOT {}).

Architect refinements (post-review):
  * ``turnover_max`` query param (default 0.20 from config) — concentrated accounts can raise it to
    reach the benchmark in one step instead of being stuck behind the single-period turnover cap.
  * available:false carries an *actionable* note — which constraint binds, the current 持仓↔基准
    distance vs the turnover cap, and what to do (raise turnover_max / 分批渐进) — not just "无可行解".
  * off-benchmark held stocks → 清仓 row labelled "universe 约束、非看空" (not a bearish call).
  * RM-date provenance — the risk model may lag the decision date (e.g. RM @ 06-16 vs holdings @
    06-26); the response honestly surfaces ``risk_model_date`` + a note, rather than implying same-day.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.quant.portfolio_optimizer.pit import optimize_portfolio_as_of
from src.quant.portfolio_optimizer.pit_inputs import benchmark_weights
from src.quant.portfolio_optimizer.solver import OptimizerSettings
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.account.account_attribution_service import account_holdings_allocation
from src.services.portfolio.portfolio_advisory_tca import attach_tca_estimate
from src.utils.dates import flexible_date_value as _date_value

_STORE = TimescaleHistoricalStore()
_HOLD_BAND = 0.005  # |Δweight| < 0.5% → 维持 (HOLD): small diffs are not traded
_EPS = 1e-9
_OFF_BENCHMARK_NOTE = "universe 约束(非基准成分),清仓为出库、非看空"

# optimizer/TCA component name → (frontend label, unit)
_TCA_LABELS: dict[str, tuple[str, str]] = {
    "explicit_fee": ("佣金", "元"),
    "commission": ("佣金", "元"),
    "spread": ("价差成本", "元"),
    "market_impact": ("冲击成本", "元"),
    "impact": ("冲击成本", "元"),
}


def account_rebalance_report(
    *,
    user_id: int,
    account_id: int,
    benchmark_index_code: str = "000300.SH",
    use_alpha: bool = False,
    turnover_max: float | None = None,
    as_of: date | str | None = None,
) -> dict[str, Any]:
    decision = _date_value(as_of) if as_of else _STORE.latest_synced_market_date()
    if decision is None:
        return _empty("no synced market date")

    allocation = account_holdings_allocation(user_id=user_id, account_id=account_id, as_of=decision)
    held = dict(allocation.get("weights") or {})
    aum = allocation.get("total_assets")
    benchmark = benchmark_weights(benchmark_index_code, decision)
    if not benchmark:
        return _empty(f"no benchmark constituents ({benchmark_index_code} @ {decision.isoformat()})")

    codes = sorted(set(benchmark) | set(held))
    if use_alpha:
        alpha = _composite_alpha(codes, decision)
        if not alpha:
            return _empty("composite_score alpha unavailable")
    else:
        alpha = {c: 0.0 for c in codes}  # pure-risk: 0-alpha over the universe (alpha={} → empty universe)
    previous = {c: float(held.get(c, 0.0)) for c in codes}

    # 单期换手上限：默认走 config(0.20)；集中账户可经 query 调高一步到位
    settings = OptimizerSettings()
    if turnover_max is not None:
        settings = replace(settings, turnover_max=float(turnover_max))
    # 当前持仓到基准的单边换手距离(L1)——用于 infeasible 时的可操作诊断
    gap_turnover = sum(abs(benchmark.get(c, 0.0) - previous.get(c, 0.0)) for c in codes)

    try:
        result = optimize_portfolio_as_of(
            as_of=decision,
            alpha_by_code=alpha,
            previous_weights=previous,
            benchmark_index_code=benchmark_index_code,
            settings=settings,
            aum=aum,
        )
        result = attach_tca_estimate(result)
    except Exception as exc:  # noqa: BLE001 — risk-model/factor data missing → honest empty
        return _empty(f"optimizer: {str(exc)[:160]}")

    return adapt_rebalance_report(
        result,
        held=held,
        low_confidence=use_alpha,
        gap_turnover=gap_turnover,
        turnover_max=settings.turnover_max,
    )


def _composite_alpha(codes: list[str], d: date) -> dict[str, float]:
    # source='factor_service'(必):PK 加 source 后 A/B/zoo 的 composite_score 并存(不同口径);本路径要
    # 当日生产 A 的 composite(FACTOR_WEIGHTS),非 B(factor_history_asof,0.30/0.15/0.35/0.20)或 zoo。
    rows = fetch_all(
        """
        SELECT latest.ts_code, latest.score
        FROM unnest(CAST(:codes AS text[])) AS requested(ts_code)
        JOIN LATERAL (
            SELECT snapshot.ts_code, snapshot.factor_value::double precision AS score
            FROM ts_factor_snapshots snapshot
            WHERE snapshot.ts_code = requested.ts_code
              AND snapshot.factor_name = 'composite_score'
              AND snapshot.source = 'factor_service'
              AND snapshot.factor_date <= :d
            ORDER BY snapshot.factor_date DESC
            LIMIT 1
        ) latest ON TRUE
        """,
        {"codes": sorted({str(c).upper() for c in codes if c}), "d": d},
    )
    return {str(r["ts_code"]).upper(): float(r["score"]) for r in rows if r.get("score") is not None}


# --------------------------------------------------------------------------- #
# adapter: optimizer result + TCA → frontend rebalanceSchema (× 100, Chinese action)
# --------------------------------------------------------------------------- #
def adapt_rebalance_report(
    result: dict[str, Any],
    *,
    held: dict[str, float],
    low_confidence: bool = False,
    gap_turnover: float | None = None,
    turnover_max: float | None = None,
) -> dict[str, Any]:
    as_of, risk_model_date = _provenance_fields(result)
    target_weights = result.get("target_weights") or []
    if not target_weights:
        out = _empty(_diagnose_unavailable(result, gap_turnover=gap_turnover, turnover_max=turnover_max))
        out["as_of"], out["risk_model_date"] = as_of, risk_model_date
        out["degraded"] = bool(result.get("degraded"))
        out["degrade_reasons"] = list(result.get("degrade_reasons") or [])
        return out
    rows = _rebalance_rows(target_weights, held)
    note = "仅建议·不执行真实下单。TCA 为估算(非执行、低置信研究先验);组合容量(缺口③)未接入。"
    if low_confidence:
        note = "⚠️ 目标权重含未验 alpha(composite_score 研究先验、低置信)。" + note
    binding = _binding_note(result, turnover_max=turnover_max)
    if binding:
        note += binding
    prov = _provenance_note(risk_model_date, as_of)
    if prov:
        note += prov
    degrade_reasons = [str(reason) for reason in result.get("degrade_reasons") or []]
    if degrade_reasons:
        note += "降级:" + "、".join(degrade_reasons) + "。"
    return {
        "available": True,
        "degraded": bool(result.get("degraded") or degrade_reasons),
        "degrade_reasons": degrade_reasons,
        "rows": rows,
        "tca": _tca_rows(result.get("tca_estimate") or {}),
        "capacity": None,  # 缺口③ deferred — FE renders the placeholder; never fabricated
        "active_exposure": _active_exposure(result.get("active_exposure") or {}),
        "note": note,
        "as_of": as_of,
        "risk_model_date": risk_model_date,
    }


def _rebalance_rows(target_weights: list[dict[str, Any]], held: dict[str, float]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for tw in target_weights:
        code = str(tw.get("ts_code") or "")
        if not code:
            continue
        seen.add(code)
        current = _to_float(tw.get("previous_weight"))
        target = _to_float(tw.get("weight"))
        if abs(current) < _EPS and abs(target) < _EPS:
            continue  # neither held nor targeted → skip
        rows.append(_row(code, tw.get("stock_name"), current, target))
    # held off-benchmark stocks (not in the optimizer universe) → honest 清仓 rows, not silently dropped;
    # labelled "universe 约束、非看空" so 清仓 isn't read as a bearish call
    for code, weight in held.items():
        if code not in seen and _to_float(weight) > _EPS:
            rows.append(_row(code, None, _to_float(weight), 0.0, note=_OFF_BENCHMARK_NOTE))
    rows.sort(key=lambda r: abs(r["diff"]), reverse=True)
    return rows


def _row(code: str, name: Any, current: float, target: float, *, note: str | None = None) -> dict[str, Any]:
    diff = target - current
    return {
        "ts_code": code,
        "stock_name": name,
        "current_weight": round(current * 100.0, 4),
        "target_weight": round(target * 100.0, 4),
        "diff": round(diff * 100.0, 4),
        "action": _action(current, target, diff),
        "note": note,
    }


def _action(current: float, target: float, diff: float) -> str:
    if abs(target) < _EPS and current > _EPS:
        return "清仓"
    if abs(diff) < _HOLD_BAND:
        return "维持"
    return "加仓" if diff > 0 else "减持"


def _tca_rows(tca_estimate: dict[str, Any]) -> list[dict[str, Any]]:
    components = tca_estimate.get("components") or {}
    rows: list[dict[str, Any]] = []
    for name, cost in components.items():
        label, unit = _TCA_LABELS.get(str(name), (str(name), "元"))
        rows.append({"label": label, "value": round(_to_float(cost), 2), "unit": unit})
    total = tca_estimate.get("total_cost")
    if total is not None:
        rows.append({"label": "合计", "value": round(_to_float(total), 2), "unit": "元"})
    return rows


def _active_exposure(active: dict[str, Any]) -> list[dict[str, Any]]:
    industry = active.get("industry") or {}
    out: list[dict[str, Any]] = []
    for name, value in industry.items():
        if isinstance(value, dict):
            out.append({
                "industry": name,
                "weight": _pct_or_none(value.get("weight")),
                "benchmark_weight": _pct_or_none(value.get("benchmark_weight")),
                "active": _pct_or_none(value.get("active")),
            })
        else:
            out.append({"industry": name, "weight": None, "benchmark_weight": None, "active": _pct_or_none(value)})
    return out


def _diagnose_unavailable(result: dict[str, Any], *, gap_turnover: float | None, turnover_max: float | None) -> str:
    """available:false 的可操作诊断:为什么(哪个约束触界)+ 当前换手 vs 上限 + 怎么办。"""
    missing = result.get("missing") or {}
    if missing:
        return "优化器数据不足(" + "、".join(sorted(missing)) + ");检查风险模型/流动性数据是否齐备"
    feasibility = result.get("feasibility") or {}
    reasons = feasibility.get("infeasible_reasons") or []
    names = {str(r.get("constraint")) for r in reasons if isinstance(r, dict)} | {str(c) for c in (result.get("binding_constraints") or [])}
    parts = ["单期约束内无可行解"]
    if gap_turnover is not None and turnover_max:
        parts.append(f"当前持仓与基准的单边换手距离≈{gap_turnover * 100.0:.1f}%、换手上限 turnover_max={turnover_max * 100.0:.1f}%")
    turnover_binds = ("turnover" in names) or (gap_turnover is not None and turnover_max and gap_turnover > turnover_max + _EPS)
    if turnover_binds:
        parts.append("当前持仓离基准较远、单期换手上限内到不了位:可调高 turnover_max(query 参)看一步到位,或维持上限分批渐进调仓")
    elif "budget" in names:
        parts.append("可投预算约束触界:检查现金上下限设置")
    elif names & {"factor_exposure", "tracking_error", "max_weight", "weight_bounds"}:
        parts.append("风格/行业主动暴露、跟踪误差或单票权重约束触界:可适度放宽相关约束或分批调仓")
    else:
        parts.append("可放宽相关约束或分批渐进调仓")
    return ";".join(parts)


def _binding_note(result: dict[str, Any], *, turnover_max: float | None) -> str:
    """available:true 但有约束触顶:轻量提示(集中账户提示可放宽一步到位)。"""
    binding = {str(c) for c in (result.get("binding_constraints") or [])}
    if not binding:
        return ""
    if "turnover" in binding and turnover_max:
        return f"换手已触上限 turnover_max={turnover_max * 100.0:.1f}%(可调高 query 参一步到位、或维持分批渐进)。"
    labels = {"budget": "可投预算", "max_weight": "单票权重", "tracking_error": "跟踪误差"}
    hit = "、".join(labels.get(c, c) for c in sorted(binding))
    return f"约束触顶:{hit}(目标权重已在约束边界)。"


def _provenance_fields(result: dict[str, Any]) -> tuple[str | None, str | None]:
    prov = result.get("provenance") or {}
    as_of = _date_str(result.get("as_of") or prov.get("decision_as_of"))
    risk_model_date = _date_str(prov.get("risk_forecast_date"))
    return as_of, risk_model_date


def _provenance_note(risk_model_date: str | None, as_of: str | None) -> str:
    if not risk_model_date:
        return ""
    if as_of and risk_model_date != as_of:
        return f"风险模型数据截至 {risk_model_date}(决策日 {as_of}、采用最新可用)。"
    return f"风险模型数据截至 {risk_model_date}。"


def _empty(reason: str) -> dict[str, Any]:
    """DE-FAB empty-state — no fabricated rows/tca/capacity, just an honest unavailable + reason."""
    return {
        "available": False,
        "degraded": False,
        "degrade_reasons": [],
        "rows": [],
        "tca": [],
        "capacity": None,
        "active_exposure": [],
        "note": f"调仓建议不可用:{reason}",
        "as_of": None,
        "risk_model_date": None,
    }


def _date_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)
    return text[:10] if len(text) >= 10 else text


def _pct_or_none(value: Any) -> float | None:
    if value is None:
        return None
    return round(float(value) * 100.0, 4)


def _to_float(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value)
