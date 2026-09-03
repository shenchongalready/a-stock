from __future__ import annotations

from typing import Any

import pytest

from src.services.data_sync.task_outcome_service import (
    ChildOutcome,
    ChildOutcomeState,
    ChildTaskFailed,
    TaskResultContractError,
    validate_task_result,
)
from src.services.task_handler_parts import data_plans
from src.workers import tasks


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("task_type", "result", "reason"),
    [
        ("smoke", {"ok": False}, "ok_false"),
        ("smoke", {"success": False}, "success_false"),
        (
            "factor.snapshot_backfill",
            {"ts_code_count": 2, "processed_count": 1, "failed_count": 0, "failed": []},
            "count_mismatch",
        ),
        (
            "factor.snapshot_backfill",
            {"ts_code_count": 1, "processed_count": 1, "failed_count": 1, "failed": [{"code": "x"}]},
            "failed_nonzero",
        ),
        ("smoke", {"status_counts": {"RUNNING": 1}}, "status_counts_running_nonzero"),
        ("smoke", {"unit_status_counts": {"RUNNING": 1}}, "unit_status_counts_running_nonzero"),
        ("smoke", {"unit_counts": {"running": 1}}, "unit_counts_running_nonzero"),
        ("smoke", {"unit_counts": {"STALE": 1}}, "unit_counts_stale_nonzero"),
        ("smoke", {"counts": {"RUNNING": 1}}, "counts_running_nonzero"),
        ("smoke", {"planned": 2, "processed": 1}, "count_mismatch"),
        (
            "smoke",
            {"required_artifacts": {"document": {"required": True, "present": False}}},
            "required_artifact_missing",
        ),
        (
            "market.research_snapshot_pipeline",
            {"ok": True, "step_count": 2, "results": [{"ok": True}]},
            "pipeline_step_count_mismatch",
        ),
    ],
)
def test_terminal_contract_rejects_every_silent_failure_shape(
    task_type: str,
    result: dict[str, Any],
    reason: str,
) -> None:
    with pytest.raises(TaskResultContractError, match=reason):
        validate_task_result(task_type, result)


def test_terminal_contract_accepts_complete_batch_and_honest_availability() -> None:
    batch = {
        "ts_code_count": 2,
        "processed_count": 2,
        "ok_count": 2,
        "failed_count": 0,
        "failed": [],
        "required_artifacts": {"long_rows": True},
    }
    assert validate_task_result("factor.snapshot_backfill", batch) is batch
    insufficient = {"status": "insufficient_data", "as_of": None, "persisted": False}
    assert validate_task_result("factor.direction_monitor", insufficient) is insufficient


@pytest.mark.parametrize(
    ("actual", "reason"),
    [(0, "output_empty"), (12, "output_below_floor")],
)
def test_required_artifact_floor_is_a_typed_success_boundary(
    actual: int,
    reason: str,
) -> None:
    with pytest.raises(TaskResultContractError, match=reason) as exc_info:
        validate_task_result(
            "factor.snapshot_backfill",
            {
                "required_artifacts": {
                    "snapshot_documents": {
                        "required": True,
                        "present": False,
                        "actual": actual,
                        "minimum": 100,
                    }
                }
            },
        )

    assert exc_info.value.reason.startswith(f"{reason}:snapshot_documents:")


def test_runner_projects_typed_contract_error_to_failed_path(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(tasks, "_run_handler_with_tenant_context", lambda *_args: {"ok": False})
    monkeypatch.setattr(tasks, "get_task_handler", lambda _task_type: object())
    monkeypatch.setattr(tasks, "task_checkpoint", lambda *_args: None)
    monkeypatch.setattr(tasks, "is_task_cancellation_requested", lambda _task_id: False)

    def failed(task_id: int, task_type: str, exc: Exception) -> dict[str, Any]:
        captured.update(task_id=task_id, task_type=task_type, exc=exc)
        return {"status": "failed", "error_code": type(exc).__name__}

    monkeypatch.setattr(tasks, "_handle_task_exception", failed)
    monkeypatch.setattr(tasks, "mark_task_succeeded", lambda *_args, **_kwargs: pytest.fail("must not succeed"))
    result = tasks._run_claimed_task(
        71,
        {"task_type": "smoke", "payload": {}},
        {"deadline_at": None},
    )
    assert result == {"status": "failed", "error_code": "TaskResultContractError"}
    assert isinstance(captured["exc"], TaskResultContractError)


def test_catchup_failure_preserves_bounded_child_outcomes() -> None:
    failure = ChildOutcome(
        ChildOutcomeState.FAILED,
        "ok_false",
        public_summary="safe child failure",
        reference_id="TASK-ERR-0000000000000000",
    )
    summary = {
        "plan_status": "ready",
        "action_count": 2,
        "ok_count": 1,
        "failed_count": 1,
        "results": [
            {"action_id": "market", "task_type": "market.incremental_sync", "ok": True, "result": {"large": "omitted"}},
            {"action_id": "factor", "task_type": "factor.snapshot_backfill", "ok": False, "error": "safe child failure"},
        ],
    }
    with pytest.raises(ChildTaskFailed) as exc_info:
        data_plans._raise_plan_failures([failure], summary)
    assert exc_info.value.terminal_result == {
        "plan_status": "ready",
        "action_count": 2,
        "ok_count": 1,
        "failed_count": 1,
        "child_outcomes": [
            {"action_id": "market", "task_type": "market.incremental_sync", "ok": True, "error": None},
            {"action_id": "factor", "task_type": "factor.snapshot_backfill", "ok": False, "error": "safe child failure"},
        ],
    }
