from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

import pytest

from src.infrastructure.task_execution_context import (
    TaskCancellationRequested,
    TaskDeadlineExceeded,
    TaskLeaseLost,
)
from src.services.data_sync import data_catchup_plan_service as plan_service
from src.services.data_sync.task_outcome_service import ChildTaskFailed
from src.services.task_handler_parts import data_plans, snapshots


pytestmark = pytest.mark.unit
TARGET = date(2026, 7, 20)


def _latest(value: date = TARGET) -> dict[str, date]:
    return {dataset: value for dataset in plan_service.ALL_MARKET_DATASETS}


def _readiness_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "factor_snapshot_ready": True,
        "regime_ready": True,
        "coverage_snapshot_ready": True,
        "coverage_summary_ready": True,
        "daily_returns_ready": True,
        "market_returns_ready": True,
        "factor_validation_ready": True,
        "event_pending_count": 0,
        "event_pending_earliest": None,
        "event_source_latest": TARGET,
        "event_snapshot_latest": TARGET,
    }
    row.update(overrides)
    return row


def _factor_cache_row(factor: str, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "factor": factor,
        "horizon_days": plan_service._REFRESH_HORIZON_DAYS,
        "window_days": plan_service._REFRESH_WINDOW_DAYS,
        "quantiles": plan_service._CACHE_QUANTILES,
        "min_samples_per_date": plan_service._CACHE_MIN_SAMPLES,
        "data_latest_date": TARGET,
    }
    row.update(overrides)
    return row


def _readiness_from_factor_rows(rows: list[dict[str, Any]], calls: list[tuple[str, dict[str, Any]]]):  # noqa: ANN202
    def fake_one(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        calls.append((sql, params))
        matching = {
            row["factor"]
            for row in rows
            if row["factor"] in params["validation_factors"]
            and row["horizon_days"] == params["validation_horizon_days"]
            and row["window_days"] == params["validation_window_days"]
            and row["quantiles"] == params["validation_quantiles"]
            and row["min_samples_per_date"] == params["validation_min_samples"]
            and row["data_latest_date"] == params["research_target"]
        }
        return _readiness_row(
            factor_validation_ready=len(matching) == params["validation_factor_count"]
        )

    return fake_one


def _candidate_action(action_id: str, task_type: str) -> dict[str, Any]:
    return {
        "sequence": 10,
        "action_id": action_id,
        "readiness": "ready_to_queue",
        "task_type": task_type,
        "payload": {},
    }


def _wire_runner(monkeypatch: pytest.MonkeyPatch, plan: dict[str, Any]) -> None:
    monkeypatch.setattr(data_plans, "build_data_catchup_plan", lambda **_kwargs: plan)
    monkeypatch.setattr(data_plans, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(data_plans, "is_task_cancellation_requested", lambda _task_id: False)
    monkeypatch.setattr(data_plans, "mark_task_cancelled", lambda *_args, **_kwargs: None)


def test_readiness_is_one_bounded_query_and_all_fresh_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        plan_service,
        "_one",
        lambda sql, params: calls.append((sql, params)) or _readiness_row(),
    )

    actions = plan_service.build_canonical_followup_actions(max_symbols=300, latest=_latest())

    assert actions == []
    assert len(calls) == 1
    sql, params = calls[0]
    assert "factor_date = :research_target" in sql
    assert "source = 'factor_service'" in sql
    assert "event_time >= :event_window_start" in sql
    assert "event_time < :event_window_end" in sql
    assert "ORDER BY i.id ASC" in sql and "LIMIT :pending_limit" in sql
    assert "MAX(factor_date)" not in sql
    assert params["pending_limit"] == 5000
    assert "horizon_days = :validation_horizon_days" in sql
    assert "window_days = :validation_window_days" in sql
    assert "quantiles = :validation_quantiles" in sql
    assert "min_samples_per_date = :validation_min_samples" in sql
    assert "data_latest_date = :research_target" in sql
    assert "data_latest_date >= :research_target" not in sql
    assert params["validation_horizon_days"] == plan_service._REFRESH_HORIZON_DAYS
    assert params["validation_window_days"] == plan_service._REFRESH_WINDOW_DAYS
    assert params["validation_quantiles"] == plan_service._CACHE_QUANTILES
    assert params["validation_min_samples"] == plan_service._CACHE_MIN_SAMPLES


@pytest.mark.parametrize(
    ("rows", "research_needed"),
    [
        pytest.param(
            [_factor_cache_row(factor, horizon_days=21) for factor in plan_service.DEFAULT_FACTORS],
            True,
            id="five-default-factors-with-wrong-parameters",
        ),
        pytest.param(
            [
                *[_factor_cache_row(factor) for factor in plan_service.DEFAULT_FACTORS[:-1]],
                _factor_cache_row(plan_service.DEFAULT_FACTORS[-1], quantiles=4),
            ],
            True,
            id="four-correct-one-only-wrong-parameter",
        ),
        pytest.param(
            [_factor_cache_row(factor) for factor in plan_service.DEFAULT_FACTORS],
            False,
            id="five-correct-exact-target",
        ),
        pytest.param(
            [
                _factor_cache_row(factor, data_latest_date=TARGET.replace(day=21))
                for factor in plan_service.DEFAULT_FACTORS
            ],
            True,
            id="future-date-does-not-satisfy-target",
        ),
    ],
)
def test_factor_validation_readiness_requires_exact_endpoint_cache_key(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any]],
    research_needed: bool,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(plan_service, "_one", _readiness_from_factor_rows(rows, calls))

    actions = plan_service.build_canonical_followup_actions(max_symbols=300, latest=_latest())

    assert ("factor_snapshot_catchup" in {action["action_id"] for action in actions}) is research_needed
    assert len(calls) == 1


def test_any_research_product_stale_selects_complete_six_step_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        plan_service,
        "_one",
        lambda _sql, _params: _readiness_row(
            regime_ready=False,
            coverage_snapshot_ready=False,
            coverage_summary_ready=False,
            daily_returns_ready=False,
            market_returns_ready=False,
            factor_validation_ready=False,
        ),
    )

    actions = plan_service.build_canonical_followup_actions(max_symbols=123, latest=_latest())
    research = actions[0]

    assert research["action_id"] == "factor_snapshot_catchup"
    assert research["task_type"] == "market.research_snapshot_pipeline"
    assert list(research["payload"]) == [
        "factor_snapshot",
        "market_regime_snapshot",
        "data_coverage_snapshot",
        "data_coverage_summary",
        "daily_returns",
        "factor_validation",
    ]
    assert research["payload"]["factor_snapshot"]["start_date"] == TARGET.isoformat()
    assert research["payload"]["factor_snapshot"]["max_symbols"] == 123


def test_event_validation_fresh_but_study_stale_selects_two_step_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        plan_service,
        "_one",
        lambda _sql, _params: _readiness_row(event_snapshot_latest=TARGET.replace(day=19)),
    )

    actions = plan_service.build_canonical_followup_actions(max_symbols=10, latest=_latest())

    assert [action["action_id"] for action in actions] == ["event_validation_catchup"]
    assert actions[0]["task_type"] == "event.postmarket_pipeline"
    assert list(actions[0]["payload"]) == ["event_validation", "event_study_snapshot"]


def test_plan_action_ids_and_include_followups_remain_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    latest_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(plan_service, "_latest_open_trade_date", lambda *_args, **_kwargs: TARGET)
    monkeypatch.setattr(
        plan_service,
        "latest_dataset_dates",
        lambda datasets: latest_calls.append(tuple(datasets)) or _latest(),
    )
    monkeypatch.setattr(plan_service, "_announcement_catchup_action", lambda **_kwargs: None)
    monkeypatch.setattr(plan_service, "_one", lambda _sql, _params: _readiness_row(regime_ready=False, event_pending_count=2))

    plan = plan_service.build_data_catchup_plan(
        now=datetime(2026, 7, 20, 21, 0),
        include_news=False,
        include_fundamentals=False,
    )
    no_followups = plan_service.build_data_catchup_plan(
        now=datetime(2026, 7, 20, 21, 0),
        include_news=False,
        include_fundamentals=False,
        include_followups=False,
    )

    assert [action["action_id"] for action in plan["actions"]] == [
        "factor_snapshot_catchup",
        "event_validation_catchup",
    ]
    assert no_followups["actions"] == []
    assert all(call == plan_service.ALL_MARKET_DATASETS for call in latest_calls)


def test_core_advance_defers_candidates_and_rebuilds_both_from_final_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "status": "ready",
        "target_trade_date": TARGET.isoformat(),
        "actions": [
            _candidate_action("market_incremental_catchup", "market.incremental_sync"),
            {**_candidate_action("factor_snapshot_catchup", "old.wrong.factor"), "sequence": 20},
            {**_candidate_action("event_validation_catchup", "old.wrong.event"), "sequence": 30},
        ],
    }
    _wire_runner(monkeypatch, plan)
    latest_calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(
        plan_service,
        "latest_dataset_dates",
        lambda datasets: latest_calls.append(tuple(datasets)) or _latest(),
    )
    monkeypatch.setattr(
        plan_service,
        "_canonical_pipeline_readiness",
        lambda **_kwargs: {
            "research_ready": False,
            "research_missing": ["factor_validation"],
            "event_ready": False,
            "event_pending_count": 3,
        },
    )
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        data_plans,
        "get_task_handler",
        lambda task_type: lambda _task_id, payload: calls.append((task_type, payload)) or {"ok": True},
    )

    result = data_plans._data_catchup_once_task(9, {})

    assert [task_type for task_type, _payload in calls] == [
        "market.incremental_sync",
        "market.research_snapshot_pipeline",
        "event.postmarket_pipeline",
    ]
    assert [item["action_id"] for item in result["results"]] == [
        "market_incremental_catchup",
        "factor_snapshot_catchup",
        "event_validation_catchup",
    ]
    assert len(latest_calls) == 1
    assert calls[1][1]["factor_snapshot"]["end_date"] == TARGET.isoformat()


def test_explicit_pipeline_action_runs_without_implicitly_selected_core(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "status": "ready",
        "target_trade_date": TARGET.isoformat(),
        "actions": [
            _candidate_action("market_incremental_catchup", "market.incremental_sync"),
            {**_candidate_action("factor_snapshot_catchup", "market.research_snapshot_pipeline"), "sequence": 20},
        ],
    }
    _wire_runner(monkeypatch, plan)
    calls: list[str] = []
    monkeypatch.setattr(
        data_plans,
        "get_task_handler",
        lambda task_type: lambda _task_id, _payload: calls.append(task_type) or {"ok": True},
    )

    data_plans._data_catchup_once_task(10, {"action_ids": ["factor_snapshot_catchup"]})

    assert calls == ["market.research_snapshot_pipeline"]


def test_dynamic_followups_honor_include_false_and_explicit_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "status": "ready",
        "target_trade_date": TARGET.isoformat(),
        "actions": [
            _candidate_action("market_incremental_catchup", "market.incremental_sync"),
            {**_candidate_action("factor_snapshot_catchup", "market.research_snapshot_pipeline"), "sequence": 20},
            {**_candidate_action("event_validation_catchup", "event.postmarket_pipeline"), "sequence": 30},
        ],
    }
    _wire_runner(monkeypatch, plan)
    monkeypatch.setattr(plan_service, "latest_dataset_dates", lambda _datasets: _latest())
    monkeypatch.setattr(
        plan_service,
        "_canonical_pipeline_readiness",
        lambda **_kwargs: {
            "research_ready": False,
            "research_missing": ["coverage_summary"],
            "event_ready": False,
            "event_pending_count": 2,
        },
    )
    calls: list[str] = []
    monkeypatch.setattr(
        data_plans,
        "get_task_handler",
        lambda task_type: lambda _task_id, _payload: calls.append(task_type) or {"ok": True},
    )

    data_plans._data_catchup_once_task(
        101,
        {"action_ids": ["market_incremental_catchup", "factor_snapshot_catchup"]},
    )
    assert calls == ["market.incremental_sync", "market.research_snapshot_pipeline"]

    calls.clear()
    data_plans._data_catchup_once_task(102, {"include_followups": False})
    assert calls == ["market.incremental_sync"]


def test_successful_enrichment_alone_recomputes_canonical_followups(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "status": "ready",
        "target_trade_date": TARGET.isoformat(),
        "actions": [_candidate_action("market_enrichment_catchup", "market.incremental_sync")],
    }
    _wire_runner(monkeypatch, plan)
    monkeypatch.setattr(plan_service, "latest_dataset_dates", lambda _datasets: _latest())
    monkeypatch.setattr(
        plan_service,
        "_canonical_pipeline_readiness",
        lambda **_kwargs: {
            "research_ready": False,
            "research_missing": ["market_regime"],
            "event_ready": True,
        },
    )
    calls: list[str] = []
    monkeypatch.setattr(
        data_plans,
        "get_task_handler",
        lambda task_type: lambda _task_id, _payload: calls.append(task_type) or {"ok": True},
    )

    data_plans._data_catchup_once_task(103, {})

    assert calls == ["market.incremental_sync", "market.research_snapshot_pipeline"]


def test_canonical_failure_does_not_block_independent_event_but_fails_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "status": "ready",
        "target_trade_date": TARGET.isoformat(),
        "actions": [_candidate_action("market_incremental_catchup", "market.incremental_sync")],
    }
    _wire_runner(monkeypatch, plan)
    monkeypatch.setattr(plan_service, "latest_dataset_dates", lambda _datasets: _latest())
    monkeypatch.setattr(
        plan_service,
        "_canonical_pipeline_readiness",
        lambda **_kwargs: {
            "research_ready": False,
            "research_missing": ["daily_returns"],
            "event_ready": False,
            "event_pending_count": 1,
        },
    )
    calls: list[str] = []

    def handler_for(task_type: str):  # noqa: ANN202
        def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
            calls.append(task_type)
            return {"failed_count": 1} if task_type == "market.research_snapshot_pipeline" else {"ok": True}

        return handler

    monkeypatch.setattr(data_plans, "get_task_handler", handler_for)

    with pytest.raises(ChildTaskFailed):
        data_plans._data_catchup_once_task(11, {})

    assert calls == ["market.incremental_sync", "market.research_snapshot_pipeline", "event.postmarket_pipeline"]


def test_canonical_research_pipeline_stops_at_first_failed_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)
    calls: list[str] = []

    def handler_for(task_type: str):  # noqa: ANN202
        def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
            calls.append(task_type)
            return {"failed_count": 1} if task_type == "data.coverage_snapshot" else {"ok": True}

        return handler

    monkeypatch.setattr(snapshots, "get_task_handler", handler_for)

    with pytest.raises(ChildTaskFailed):
        snapshots._postmarket_research_snapshot_pipeline_task(12, {})

    assert calls == ["factor.snapshot_backfill", "market.regime_snapshot", "data.coverage_snapshot"]


def test_existing_canonical_handlers_keep_six_and_two_step_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "update_task_progress", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(snapshots, "is_task_cancellation_requested", lambda _task_id: False)
    calls: list[str] = []
    monkeypatch.setattr(
        snapshots,
        "get_task_handler",
        lambda task_type: lambda _task_id, _payload: calls.append(task_type) or {"ok": True},
    )

    snapshots._postmarket_research_snapshot_pipeline_task(121, {})
    assert calls == [
        "factor.snapshot_backfill",
        "market.regime_snapshot",
        "data.coverage_snapshot",
        "data.coverage_summary_refresh",
        "market.daily_returns_refresh",
        "factor.validation_refresh",
    ]

    calls.clear()
    snapshots._postmarket_event_pipeline_task(122, {})
    assert calls == ["event.validation_backfill", "event.study_snapshot"]


@pytest.mark.parametrize(
    "halt",
    [
        TaskCancellationRequested(task_id=13, stage="child"),
        TaskDeadlineExceeded(
            task_id=13,
            stage="child",
            deadline_at=datetime(2026, 7, 20, tzinfo=timezone.utc),
            cutoff_at=datetime(2026, 7, 20, tzinfo=timezone.utc),
            observed_at=datetime(2026, 7, 20, tzinfo=timezone.utc),
        ),
        TaskLeaseLost(task_id=13, stage="child"),
    ],
)
def test_plan_child_preserves_control_flow_halts(halt: BaseException) -> None:
    def handler(_task_id: int, _payload: dict[str, Any]) -> dict[str, Any]:
        raise halt

    with pytest.raises(type(halt)):
        data_plans._run_plan_child(
            task_id=13,
            parent_task_type="data.catchup_once",
            child_task_type="market.research_snapshot_pipeline",
            handler=handler,
            payload={},
        )
