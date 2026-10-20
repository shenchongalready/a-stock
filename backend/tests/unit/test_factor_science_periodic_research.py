from __future__ import annotations

import json
from datetime import date

import pytest

from src.services.data_sync.task_handlers import get_task_handler, known_task_types
from src.services.factor import factor_science_research_service as service


pytestmark = pytest.mark.unit


def test_factor_science_periodic_research_task_is_registered() -> None:
    assert "factor_science.periodic_research" in known_task_types()
    assert get_task_handler("factor_science.periodic_research") is not None


def test_periodic_research_skips_outside_target_month() -> None:
    result = service.run_factor_science_periodic_research(
        as_of=date(2026, 6, 22),
        run_evaluation=False,
    )

    assert result["status"] == "skipped"
    assert result["reason"] == "outside_factor_science_research_window"
    assert result["observability_level"] == "INFO"


def test_periodic_research_skips_when_coverage_gate_fails(monkeypatch, tmp_path) -> None:
    written: list[dict] = []
    monkeypatch.setattr(
        service,
        "fundamental_disclosure_coverage_for_period",
        lambda **kwargs: {
            "end_date": "2026-03-31",
            "min_coverage_ratio": 0.8,
            "tables": {},
        },
    )
    monkeypatch.setattr(service, "AUDIT_DIR", tmp_path)
    monkeypatch.setattr(service, "_write_periodic_audit", lambda result: written.append(result) or {"json": "audit.json"})

    result = service.run_factor_science_periodic_research(
        as_of=date(2026, 5, 20),
        period_end=date(2026, 3, 31),
        coverage_threshold=0.95,
        run_evaluation=False,
    )

    assert result["status"] == "skipped"
    assert result["reason"] == "fundamental_coverage_below_threshold"
    assert result["observability_level"] == "INFO"
    assert written and written[0]["coverage"]["min_coverage_ratio"] == 0.8


def _coverage_ok(**kwargs):
    return {
        "end_date": "2026-03-31",
        "min_coverage_ratio": 0.99,
        "tables": {},
    }


def _fresh_evidence_rows(*, admitted: bool) -> list[dict]:
    oos_rank_ic = 0.08 if admitted else -0.02
    oos_t = 5.0 if admitted else -1.0
    oos_spread = 0.02 if admitted else -0.01
    rows = [
        {
            "factor_id": "alpha101_good",
            "family": "zoo:alpha101",
            "split": "IS",
            "horizon_days": 20,
            "status": "measured",
            "samples": 100,
            "tradable_denominator": 105,
            "rank_ic": 0.06,
            "icir": 1.2,
            "t_stat_monthly_nonoverlap": 4.0,
            "top_bottom_spread": 0.015,
            "avg_monthly_turnover_top_quintile": 0.2,
            "window_start": "2021-01-04",
            "window_end": "2021-06-30",
        }
    ]
    for idx, start in enumerate(("2024-01-01", "2024-07-01", "2025-01-01"), start=1):
        rows.append(
            {
                "factor_id": "alpha101_good",
                "family": "zoo:alpha101",
                "split": "OOS",
                "horizon_days": 20,
                "status": "measured",
                "samples": 100,
                "tradable_denominator": 105,
                "rank_ic": oos_rank_ic,
                "icir": 1.5 if admitted else -0.5,
                "t_stat_monthly_nonoverlap": oos_t,
                "top_bottom_spread": oos_spread,
                "avg_monthly_turnover_top_quintile": 0.2,
                "window_start": start,
                "window_end": f"202{3 + idx}-06-30",
            }
        )
    return rows


def test_periodic_research_warns_only_from_fresh_admission(monkeypatch) -> None:
    monkeypatch.setattr(service, "fundamental_disclosure_coverage_for_period", _coverage_ok)
    monkeypatch.setattr(
        service,
        "run_fs_prep1_calibration",
        lambda config: {"evidence": _fresh_evidence_rows(admitted=True), "audit_paths": {"json": "fresh.json"}},
    )
    monkeypatch.setattr(service, "_write_periodic_audit", lambda result: {"json": "audit.json"})

    result = service.run_factor_science_periodic_research(
        as_of=date(2026, 5, 20),
        period_end=date(2026, 3, 31),
        run_evaluation=True,
    )

    assert result["status"] == "completed"
    assert result["observability_level"] == "WARN"
    assert result["admission"]["source"] == "current_evaluation"
    assert result["admission"]["summary"]["zoo_admit"] == 1
    assert result["admission"]["research_alpha_watchlist"][0]["factor_id"] == "alpha101_good"


def test_periodic_research_reports_info_when_fresh_admission_has_no_alpha(monkeypatch) -> None:
    monkeypatch.setattr(service, "fundamental_disclosure_coverage_for_period", _coverage_ok)
    monkeypatch.setattr(
        service,
        "run_fs_prep1_calibration",
        lambda config: {"evidence": _fresh_evidence_rows(admitted=False), "audit_paths": {"json": "fresh.json"}},
    )
    monkeypatch.setattr(service, "_write_periodic_audit", lambda result: {"json": "audit.json"})

    result = service.run_factor_science_periodic_research(
        as_of=date(2026, 5, 20),
        period_end=date(2026, 3, 31),
        run_evaluation=True,
    )

    assert result["status"] == "completed"
    assert result["observability_level"] == "INFO"
    assert result["admission"]["source"] == "current_evaluation"
    assert result["admission"]["summary"]["zoo_admit"] == 0


def test_periodic_research_reference_audit_does_not_drive_warn(monkeypatch, tmp_path) -> None:
    audit_path = tmp_path / "admission.json"
    audit_path.write_text(
        json.dumps(
            {
                "summary": {
                    "distinct_factor_count": 455,
                    "distinct_zoo_count": 446,
                    "zoo_admit": 2,
                    "composite_light_pass": 1,
                },
                "composite_dimension_light_gate": [{"factor_id": "liquidity", "admit": True}],
                "research_alpha_watchlist": [{"factor_id": "alpha101_001"}],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(service, "fundamental_disclosure_coverage_for_period", _coverage_ok)
    monkeypatch.setattr(service, "_write_periodic_audit", lambda result: {"json": "audit.json"})

    result = service.run_factor_science_periodic_research(
        as_of=date(2026, 5, 20),
        period_end=date(2026, 3, 31),
        admission_audit_path=str(audit_path),
        run_evaluation=False,
    )

    assert result["status"] == "completed"
    assert result["observability_level"] == "INFO"
    assert result["admission"]["status"] == "reference_only"
    assert result["admission"]["drives_observability"] is False
    assert result["admission"]["zoo_admit"] == 2
    assert result["admission"]["liquidity_light_pass"] is True
    assert result["decision_boundary"] == "evidence-only; production weights are never changed automatically"
