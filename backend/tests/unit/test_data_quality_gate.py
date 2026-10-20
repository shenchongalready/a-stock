from __future__ import annotations

from datetime import date

import pytest

from src.services.data_sync.data_freshness import lag_status
from src.services.data_sync import data_quality_gate_service
from src.services.data_sync.data_quality_gate_service import assess_data_quality, classify_data_quality


pytestmark = pytest.mark.unit


def _coverage(expected: int, present: int, missing: list[str] | None = None) -> dict[str, object]:
    return {
        "expected": expected,
        "present": present,
        "ratio": round(present / expected, 6) if expected else None,
        "missing_dates_sample": missing or [],
    }


def test_lag_status_matches_ops_boundary_semantics() -> None:
    assert lag_status(latest=None, target=date(2026, 6, 16)) == ("missing", "fail", None)
    assert lag_status(latest=date(2026, 6, 16), target=date(2026, 6, 16)) == ("current", "ok", 0)
    assert lag_status(latest=date(2026, 6, 15), target=date(2026, 6, 16), warn_after_days=1) == (
        "slightly_lagging",
        "warn",
        1,
    )
    assert lag_status(latest=date(2026, 6, 12), target=date(2026, 6, 16), warn_after_days=1) == (
        "lagging",
        "fail",
        4,
    )


def test_classify_data_quality_fresh_when_latest_and_coverage_ok() -> None:
    result = classify_data_quality(
        dataset="daily",
        latest=date(2026, 6, 16),
        target=date(2026, 6, 16),
        table_exists=True,
        coverage=_coverage(5, 5),
        warn_after_days=0,
        min_coverage_ratio=1.0,
    )

    assert result["status"] == "fresh"
    assert result["lag_days"] == 0
    assert result["coverage"]["ratio"] == pytest.approx(1.0)
    assert result["reasons"] == []


def test_classify_data_quality_marks_stale_for_lag_or_coverage_gap() -> None:
    lagged = classify_data_quality(
        dataset="daily",
        latest=date(2026, 6, 12),
        target=date(2026, 6, 16),
        table_exists=True,
        coverage=_coverage(5, 5),
        warn_after_days=0,
        min_coverage_ratio=1.0,
    )
    gap = classify_data_quality(
        dataset="daily",
        latest=date(2026, 6, 16),
        target=date(2026, 6, 16),
        table_exists=True,
        coverage=_coverage(5, 4, ["2026-06-15"]),
        warn_after_days=0,
        min_coverage_ratio=1.0,
    )

    assert lagged["status"] == "stale"
    assert "lag_days=4" in lagged["reasons"]
    assert gap["status"] == "stale"
    assert "coverage_ratio=0.8" in gap["reasons"]
    assert "coverage_missing_dates" in gap["reasons"]


def test_classify_data_quality_marks_missing_for_absent_table_or_latest() -> None:
    table_missing = classify_data_quality(
        dataset="daily",
        latest=None,
        target=date(2026, 6, 16),
        table_exists=False,
        coverage=_coverage(0, 0),
        warn_after_days=0,
        min_coverage_ratio=1.0,
    )
    latest_missing = classify_data_quality(
        dataset="daily",
        latest=None,
        target=date(2026, 6, 16),
        table_exists=True,
        coverage=_coverage(5, 0),
        warn_after_days=0,
        min_coverage_ratio=1.0,
    )

    assert table_missing["status"] == "missing"
    assert "table_missing" in table_missing["reasons"]
    assert latest_missing["status"] == "missing"
    assert "latest_missing" in latest_missing["reasons"]


def test_assess_data_quality_uses_shared_boundary_and_coverage_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(data_quality_gate_service, "latest_open_trade_date", lambda _as_of: date(2026, 6, 16))
    monkeypatch.setattr(data_quality_gate_service, "table_exists", lambda _table: True)
    monkeypatch.setattr(data_quality_gate_service, "latest_table_date", lambda _table, _date_col: date(2026, 6, 16))
    monkeypatch.setattr(
        data_quality_gate_service,
        "expected_open_trade_dates",
        lambda *, end, window_days: [date(2026, 6, 12), date(2026, 6, 15), date(2026, 6, 16)],
    )
    monkeypatch.setattr(
        data_quality_gate_service,
        "_present_dates",
        lambda *, table_name, date_col, dates: [date(2026, 6, 12), date(2026, 6, 16)],
    )

    result = assess_data_quality("daily", as_of="2026-06-18", required_window_days=3)

    assert result["dataset"] == "daily"
    assert result["status"] == "stale"
    assert result["latest_trade_date"] == "2026-06-16"
    assert result["target_trade_date"] == "2026-06-16"
    assert result["coverage"] == {
        "expected": 3,
        "present": 2,
        "ratio": 0.666667,
        "missing_dates_sample": ["2026-06-15"],
    }
    assert result["thresholds"]["required_window_days"] == 3
