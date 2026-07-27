from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from src.services.factor.factor_science_admission_service import (
    DEFAULT_ADMISSION_REFERENCE_AUDIT,
    DEFAULT_VALUE_CONFIRMATION_AUDIT,
    apply_factor_science_admission,
    reference_admission_summary,
)
from src.services.factor.factor_science_prep_service import PrepCalibrationConfig, run_fs_prep1_calibration
from src.services.fundamental.fundamental_incremental_service import fundamental_disclosure_coverage_for_period


AUDIT_DIR = Path("reports/governance")
DEFAULT_ADMISSION_AUDIT = DEFAULT_ADMISSION_REFERENCE_AUDIT
DEFAULT_TARGET_MONTHS = (5, 9, 11)


def default_research_period_end(as_of: date | None = None) -> date:
    current = as_of or date.today()
    if current.month >= 11:
        return date(current.year, 9, 30)
    if current.month >= 9:
        return date(current.year, 6, 30)
    return date(current.year, 3, 31)


def run_factor_science_periodic_research(
    *,
    as_of: date | None = None,
    period_end: date | None = None,
    target_months: tuple[int, ...] = DEFAULT_TARGET_MONTHS,
    coverage_threshold: float = 0.95,
    admission_audit_path: str = DEFAULT_ADMISSION_AUDIT,
    duplicate_audit_path: str = DEFAULT_VALUE_CONFIRMATION_AUDIT,
    run_evaluation: bool = True,
    factor_count: int = 461,
    workers: int = 8,
) -> dict[str, Any]:
    current = as_of or date.today()
    target_months = tuple(int(month) for month in target_months)
    if current.month not in target_months:
        return {
            "status": "skipped",
            "reason": "outside_factor_science_research_window",
            "as_of": current.isoformat(),
            "target_months": list(target_months),
            "observability_level": "INFO",
        }
    period = period_end or default_research_period_end(current)
    coverage = fundamental_disclosure_coverage_for_period(end_date=period, as_of_date=current)
    if float(coverage.get("min_coverage_ratio") or 0.0) < float(coverage_threshold):
        result = {
            "status": "skipped",
            "reason": "fundamental_coverage_below_threshold",
            "coverage_threshold": float(coverage_threshold),
            "coverage": coverage,
            "observability_level": "INFO",
        }
        result["audit_paths"] = _write_periodic_audit(result)
        return result

    evaluation: dict[str, Any] | None = None
    if run_evaluation:
        evaluation = run_fs_prep1_calibration(
            PrepCalibrationConfig(
                window_start=date(2021, 1, 4),
                window_end=current,
                factor_count=max(int(factor_count), 1),
                factor_batch_size=40,
                window_months=72,
                workers=max(int(workers), 1),
                max_symbols=0,
                horizons=(20,),
                run_label=f"periodic-{current.strftime('%Y%m%d')}",
                architecture="full_history",
            )
        )
    admission = _admission_from_evaluation(evaluation, duplicate_audit_path=duplicate_audit_path)
    if admission is None:
        admission = _admission_summary(admission_audit_path)
    summary = admission.get("summary") if isinstance(admission.get("summary"), dict) else admission
    admit_count = int((summary or {}).get("zoo_admit") or (summary or {}).get("admit_count") or 0)
    drives_observability = bool(admission.get("drives_observability"))
    result = {
        "status": "completed",
        "as_of": current.isoformat(),
        "period_end": period.isoformat(),
        "coverage_threshold": float(coverage_threshold),
        "coverage": coverage,
        "evaluation": evaluation,
        "admission": admission,
        "observability_level": "WARN" if drives_observability and admit_count > 0 else "INFO",
        "decision_boundary": "evidence-only; production weights are never changed automatically",
    }
    result["audit_paths"] = _write_periodic_audit(result)
    return result


def _admission_summary(path: str) -> dict[str, Any]:
    return reference_admission_summary(path)


def _admission_from_evaluation(evaluation: dict[str, Any] | None, *, duplicate_audit_path: str) -> dict[str, Any] | None:
    if not evaluation:
        return None
    evidence = evaluation.get("evidence") if isinstance(evaluation, dict) else None
    if not evidence:
        return None
    return apply_factor_science_admission(evaluation, duplicate_audit_path=duplicate_audit_path)


def _write_periodic_audit(result: dict[str, Any]) -> dict[str, str]:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    json_path = AUDIT_DIR / f"factor-science-001-periodic-research-{stamp}.json"
    md_path = AUDIT_DIR / f"factor-science-001-periodic-research-{stamp}.md"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    lines = [
        "# FACTOR-SCIENCE-001 Periodic Research",
        "",
        f"- status: `{result.get('status')}`",
        f"- observability_level: `{result.get('observability_level')}`",
        f"- reason: `{result.get('reason') or ''}`",
        f"- period_end: `{result.get('period_end') or ''}`",
        f"- decision_boundary: `{result.get('decision_boundary') or 'evidence-only'}`",
        "",
        "This audit is evidence-only. It never changes production factor weights.",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
