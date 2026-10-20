from __future__ import annotations

import pytest

import src.services.task_handler_parts.events as events
import src.services.task_handler_parts.market as market
import src.services.task_handler_parts.snapshots as snapshots
from src.services.data_sync.task_outcome_service import (
    ChildTaskFailed,
    validate_task_result,
)

pytestmark = pytest.mark.unit


def _patch_handler_runtime(monkeypatch: pytest.MonkeyPatch, module) -> None:
    monkeypatch.setattr(module, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(module, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "task_checkpoint", lambda _stage: None)


def test_factor_snapshot_existing_artifact_floors_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_handler_runtime(monkeypatch, market)
    result = {
        "ts_code_count": 1,
        "processed_count": 1,
        "failed_count": 0,
        "required_artifacts": {
            "long_rows": {"present": True, "actual": 8, "minimum": 1},
            "snapshot_documents": {"present": True, "actual": 1, "minimum": 1},
        },
    }
    monkeypatch.setattr(market, "recompute_factor_snapshots_for_universe", lambda **_kwargs: result)

    output = market._factor_snapshot_backfill_task(7, {})

    assert validate_task_result("factor.snapshot_backfill", output) is output


def test_market_regime_output_floor_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_handler_runtime(monkeypatch, events)
    monkeypatch.setattr(
        events,
        "refresh_market_regime_snapshot",
        lambda **_kwargs: {
            "latest_trade_date": "2026-09-02",
            "query_mode": "timescale_full_market_regime",
            "snapshot": {"sample_count": 5},
            "market_phase": "neutral",
            "market_label": "neutral",
            "style_tilts": ["balanced"],
        },
    )

    output = events._market_regime_snapshot_task(8, {})

    assert validate_task_result("market.regime_snapshot", output) is output
    assert output["required_artifacts"]["market_regime_samples"]["actual"] == 5


def test_coverage_snapshot_output_floors_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_handler_runtime(monkeypatch, snapshots)
    monkeypatch.setattr(
        snapshots,
        "refresh_data_coverage_snapshot",
        lambda **_kwargs: {
            "source_latest_date": "2026-09-02",
            "query_mode": "data_coverage_live_audit",
            "snapshot": {"snapshot_hit": False},
            "status": "ready",
            "grade": "A",
            "data_quality": {},
            "policy_count": 5,
            "status_counts": {"ready": 5},
            "action_counts": {},
        },
    )

    output = snapshots._data_coverage_snapshot_task(9, {})

    assert validate_task_result("data.coverage_snapshot", output) is output


def test_coverage_summary_ready_noop_is_accounted(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_handler_runtime(monkeypatch, snapshots)
    monkeypatch.setattr(
        snapshots,
        "refresh_data_coverage_summary",
        lambda **_kwargs: {
            "tables": ["ts_daily_quotes", "ts_daily_basic"],
            "refreshed": {"ts_daily_quotes": 0, "ts_daily_basic": 0},
            "refreshed_at": "2026-09-03T00:00:00",
        },
    )

    output = snapshots._data_coverage_summary_refresh_task(10, {})

    assert validate_task_result("data.coverage_summary_refresh", output) is output
    assert output["required_artifacts"]["coverage_tables_accounted"]["actual"] == 2


def test_daily_returns_three_table_floors_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_handler_runtime(monkeypatch, snapshots)
    monkeypatch.setattr(
        snapshots,
        "refresh_daily_returns",
        lambda **_kwargs: {
            "refreshed": {
                "daily_returns": 12,
                "attribution_market_returns": 2,
                "market_returns": 3,
            },
            "refreshed_at": "2026-09-03T00:00:00",
        },
    )

    output = snapshots._daily_returns_refresh_task(11, {})

    assert validate_task_result("market.daily_returns_refresh", output) is output


def test_factor_validation_each_factor_floor_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_handler_runtime(monkeypatch, snapshots)
    monkeypatch.setattr(
        snapshots,
        "refresh_factor_validation_cache",
        lambda **_kwargs: {
            "factors": ["momentum", "quality"],
            "refreshed": {"momentum": 10, "quality": 9},
            "errors": [],
            "refreshed_at": "2026-09-03T00:00:00",
        },
    )

    output = snapshots._factor_validation_refresh_task(12, {})

    assert validate_task_result("factor.validation_refresh", output) is output
    assert output["failed_count"] == 0


def test_pipeline_enforces_child_required_artifact_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_handler_runtime(monkeypatch, snapshots)
    monkeypatch.setattr(
        snapshots,
        "get_task_handler",
        lambda _name: lambda _task_id, _payload: {
            "required_artifacts": {
                "daily_returns": {"present": False, "actual": 0, "minimum": 1}
            }
        },
    )

    with pytest.raises(ChildTaskFailed, match=r"Reference: TASK-ERR-"):
        snapshots._run_pipeline_steps(
            13,
            [("market.daily_returns_refresh", {})],
            parent_task_type="market.research_snapshot_pipeline",
        )
