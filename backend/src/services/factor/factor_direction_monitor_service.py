from __future__ import annotations

import json
from datetime import date
from typing import Any, Mapping

from src.infrastructure.postgres import fetch_all, fetch_one, fetch_one_returning, fetch_val
from src.quant.risk_model.direction_monitor import factor_direction_report
from src.quant.risk_model.validation import style_exposure_orthogonality_report
from src.repositories import risk_model_repository
from src.utils.dates import flexible_date_value as date_value


FACTOR_DIRECTION_MONITOR_GUARD = {
    "read_only": True,
    "execution_status": "READ_ONLY_NOT_EXECUTABLE",
    "boundary": "records factor direction monitoring snapshots only; no prediction, recommendation, or execution integration",
}

ECONOMIC_EXPLANATION = {
    "beta": {
        "classification": "literature_definition_difference_and_sample_positive_premium",
        "label": "文献口径差异 + 本样本实证正溢价",
        "summary": "当前样本内 Beta pure factor return 为正;与低 beta anomaly 文献存在口径差异,且 2024-2026 regime 支撑较明显。",
        "implementation_review_status": "not_escalated",
    },
    "momentum": {
        "classification": "regime_driven_and_literature_definition_difference",
        "label": "regime 驱动 + 文献口径差异",
        "summary": "当前样本内 Momentum pure factor return 为正,主要由 2024 后连续贡献支撑;与 A 股传统动量弱/反转文献存在定义差异。",
        "implementation_review_status": "not_escalated",
    },
    "audit_report": (
        "resources/governance/"
        "factor-direction-monitor-fd2-beta-momentum-20260619.md"
    ),
}


def build_factor_direction_monitor_report(*, as_of: date | str | None = None) -> dict[str, Any]:
    target = _latest_factor_return_date(as_of)
    if target is None:
        return {
            "status": "insufficient_data",
            "as_of": None,
            "direction_report": {"status": "insufficient_data", "factors": {}},
            "economic_explanation": ECONOMIC_EXPLANATION,
            "orthogonality_verdict": {"status": "insufficient_data", "reason": "no factor_returns rows"},
            "missing": {"factor_returns": "missing"},
            "provenance": _provenance(),
            "display_contract": _display_contract(),
        }
    rows = fetch_all(
        """
        SELECT trade_date, factor, ret
        FROM factor_returns
        WHERE factor LIKE 'style:%'
          AND trade_date <= :as_of
        ORDER BY trade_date, factor
        """,
        {"as_of": target},
    )
    direction = factor_direction_report(rows, as_of=target)
    orthogonality = _orthogonality_verdict(target)
    missing = {}
    if direction.get("status") != "ok":
        missing["direction_report"] = direction.get("status")
    if orthogonality.get("status") == "insufficient_data":
        missing["orthogonality"] = orthogonality.get("reason") or "insufficient_data"
    return {
        "status": "ok" if not missing else "partial",
        "as_of": target.isoformat(),
        "direction_report": direction,
        "economic_explanation": ECONOMIC_EXPLANATION,
        "orthogonality_verdict": orthogonality,
        "missing": missing,
        "provenance": _provenance(),
        "display_contract": _display_contract(),
    }


def save_factor_direction_monitor_snapshot(
    *,
    report: Mapping[str, Any] | None = None,
    as_of: date | str | None = None,
    audit_id: str | None = None,
) -> dict[str, Any]:
    """Persist a factor-direction monitor report as a read-only snapshot."""
    snapshot = dict(report or build_factor_direction_monitor_report(as_of=as_of))
    target = _required_date(snapshot.get("as_of"), "report.as_of")
    row = fetch_one_returning(
        """
        INSERT INTO factor_direction_monitor_snapshots (
            as_of, status, direction_report, economic_explanation,
            orthogonality_verdict, report_snapshot, missing, provenance,
            execution_guard, audit_id, read_only, execution_status, updated_at
        ) VALUES (
            :as_of, :status, CAST(:direction_report AS jsonb),
            CAST(:economic_explanation AS jsonb), CAST(:orthogonality_verdict AS jsonb),
            CAST(:report_snapshot AS jsonb), CAST(:missing AS jsonb),
            CAST(:provenance AS jsonb), CAST(:execution_guard AS jsonb),
            :audit_id, TRUE, 'READ_ONLY_NOT_EXECUTABLE', now()
        )
        ON CONFLICT (audit_id) WHERE audit_id IS NOT NULL
        DO UPDATE SET
            status = EXCLUDED.status,
            direction_report = EXCLUDED.direction_report,
            economic_explanation = EXCLUDED.economic_explanation,
            orthogonality_verdict = EXCLUDED.orthogonality_verdict,
            report_snapshot = EXCLUDED.report_snapshot,
            missing = EXCLUDED.missing,
            provenance = EXCLUDED.provenance,
            execution_guard = EXCLUDED.execution_guard,
            read_only = TRUE,
            execution_status = 'READ_ONLY_NOT_EXECUTABLE',
            updated_at = now()
        RETURNING *
        """,
        {
            "as_of": target,
            "status": str(snapshot.get("status") or "UNKNOWN"),
            "direction_report": _json(snapshot.get("direction_report") or {}),
            "economic_explanation": _json(snapshot.get("economic_explanation") or {}),
            "orthogonality_verdict": _json(snapshot.get("orthogonality_verdict") or {}),
            "report_snapshot": _json(snapshot),
            "missing": _json(snapshot.get("missing") or {}),
            "provenance": _json(snapshot.get("provenance") or {}),
            "execution_guard": _json(FACTOR_DIRECTION_MONITOR_GUARD),
            "audit_id": audit_id or f"factor_direction_monitor:{target.isoformat()}",
        },
    )
    if row is None:
        raise RuntimeError("failed to persist factor direction monitor snapshot")
    return _decode_snapshot(row)


def get_latest_factor_direction_monitor_snapshot() -> dict[str, Any] | None:
    row = fetch_one(
        """
        SELECT *
        FROM factor_direction_monitor_snapshots
        ORDER BY as_of DESC, created_at DESC, id DESC
        LIMIT 1
        """
    )
    return _decode_snapshot(row) if row else None


def _latest_factor_return_date(as_of: date | str | None) -> date | None:
    requested = date_value(as_of) if as_of is not None else None
    if requested is not None:
        value = fetch_val(
            "SELECT MAX(trade_date) FROM factor_returns WHERE factor LIKE 'style:%' AND trade_date <= :as_of",
            {"as_of": requested},
        )
    else:
        value = fetch_val("SELECT MAX(trade_date) FROM factor_returns WHERE factor LIKE 'style:%'")
    return value if isinstance(value, date) else date_value(value)


def _orthogonality_verdict(as_of: date) -> dict[str, Any]:
    exposure_date = fetch_val(
        "SELECT MAX(trade_date) FROM factor_exposures WHERE trade_date <= :as_of",
        {"as_of": as_of},
    )
    target = exposure_date if isinstance(exposure_date, date) else date_value(exposure_date)
    if target is None:
        return {"status": "insufficient_data", "reason": "no factor_exposures rows", "as_of": as_of.isoformat()}
    exposure_rows = risk_model_repository.factor_exposures_between(start_date=target, end_date=target)
    context_rows = risk_model_repository.load_exposure_panel_context_between(start_date=target, end_date=target)
    context_by_date_code: dict[tuple[date, str], Mapping[str, Any]] = {}
    for row in context_rows:
        trade_date = date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        if trade_date is not None and code:
            context_by_date_code[(trade_date, code)] = row
    report = style_exposure_orthogonality_report({target: exposure_rows}, context_by_date_code)
    return {**report, "as_of": target.isoformat(), "pit": "uses factor_exposures with trade_date <= report.as_of"}


def _provenance() -> dict[str, Any]:
    return {
        "source_tables": ["factor_returns", "factor_exposures"],
        "direction_method": "FD-1 factor_direction_report; cumulative_return is arithmetic sum Σr",
        "orthogonality_method": "FD-3 cap-weighted exposure correlation; equal-weighted is diagnostic-only",
        "economic_explanation_source": "FD-2 audit report",
        "prediction": False,
        "execution": False,
    }


def _display_contract() -> dict[str, Any]:
    return {
        "direction_metrics": ["cumulative_return", "t_stat", "ir", "positive_day_ratio", "top_n_positive_contribution_ratio"],
        "cumulative_return_basis": "arithmetic_sum",
        "orthogonality_primary_metric": "cap_weighted_exposure_correlation",
        "equal_weighted_correlation": "diagnostic-only",
        "insufficient_policy": "show insufficient; do not impute or fabricate",
        "disclaimer": "实证方向、非预测",
    }


def _required_date(value: Any, label: str) -> date:
    parsed = date_value(value)
    if parsed is None:
        raise ValueError(f"{label} is required")
    return parsed


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _decode_snapshot(row: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in (
        "direction_report",
        "economic_explanation",
        "orthogonality_verdict",
        "report_snapshot",
        "missing",
        "provenance",
        "execution_guard",
    ):
        out[key] = _json_value(out.get(key), {} if key != "direction_report" else {})
    return out


def _json_value(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value
