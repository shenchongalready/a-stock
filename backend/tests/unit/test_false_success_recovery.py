from __future__ import annotations

import json
from contextlib import contextmanager
from copy import deepcopy

import pytest

from scripts import invalidate_false_success_task_unit as command
from src.services.data_sync import data_sync_unit_service as units


pytestmark = pytest.mark.unit


class _Rows:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def mappings(self) -> _Rows:
        return self

    def __iter__(self):
        return iter(self.rows)


class _Session:
    def __init__(self) -> None:
        self.task = {
            "id": 13660,
            "status": "succeeded",
            "result": {"ok": 1},
        }
        self.unit = {
            "id": 2627501,
            "task_run_id": 13660,
            "group_key": "risk-model:daily",
            "status": "OK",
            "metadata": {"risk_model_checkpoint": {"completed_stages": ["exposures"]}},
        }
        self.unlisted = {"id": 2627502, "status": "OK", "metadata": {"keep": True}}
        self.calls: list[tuple[str, dict]] = []

    def execute(self, statement, params):
        sql = str(statement)
        self.calls.append((sql, deepcopy(params)))
        if sql.lstrip().startswith("SELECT"):
            if params["task_id"] != self.task["id"] or params["unit_id"] != self.unit["id"]:
                return _Rows([])
            return _Rows([{"task": deepcopy(self.task), "unit": deepcopy(self.unit)}])
        if "UPDATE data_sync_units" in sql:
            self.unit.update(
                status="FAILED",
                error_code="FALSE_SUCCESS_INPUT_STALE",
                error_summary="false_success_input_stale",
                metadata={
                    "risk_model_checkpoint_invalidation": {
                        "reason": "false_success_input_stale",
                        "task_id": params["task_id"],
                        "unit_id": params["unit_id"],
                    }
                },
            )
        elif "UPDATE task_runs" in sql:
            self.task.update(
                status="failed",
                error_code="FALSE_SUCCESS_INPUT_STALE",
                error_summary="false_success_input_stale",
                result={
                    **self.task["result"],
                    "false_success_invalidation": {
                        "reason": "false_success_input_stale",
                    },
                },
            )
        return _Rows([])


def _session_scope(session: _Session):
    @contextmanager
    def scope():
        yield session

    return scope


def test_exact_pair_is_invalidated_without_touching_unlisted_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session()
    before_unlisted = deepcopy(session.unlisted)
    monkeypatch.setattr(units, "session_scope", _session_scope(session))

    result = units.invalidate_false_success_task_unit(task_id=13660, unit_id=2627501)

    assert result["before"]["task"]["status"] == "succeeded"
    assert result["before"]["unit"]["status"] == "OK"
    assert result["after"]["task"]["status"] == "failed"
    assert result["after"]["unit"]["status"] == "FAILED"
    assert "risk_model_checkpoint" not in result["after"]["unit"]["metadata"]
    assert result["after"]["unit"]["metadata"]["risk_model_checkpoint_invalidation"]["reason"] == (
        "false_success_input_stale"
    )
    assert session.unlisted == before_unlisted
    update_sql = "\n".join(sql for sql, _params in session.calls if "UPDATE" in sql)
    assert "id = :unit_id" in update_sql
    assert "id = :task_id" in update_sql
    assert "ANY(" not in update_sql


def test_unlisted_pair_is_rejected_before_any_update(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _Session()
    monkeypatch.setattr(units, "session_scope", _session_scope(session))

    with pytest.raises(units.FalseSuccessRecoveryError, match="not found"):
        units.invalidate_false_success_task_unit(task_id=13660, unit_id=2627502)

    assert len(session.calls) == 1
    assert session.task["status"] == "succeeded"
    assert session.unit["status"] == "OK"


def test_command_prints_exact_before_after(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(
        command,
        "invalidate_false_success_task_unit",
        lambda **kwargs: {
            "task_id": kwargs["task_id"],
            "unit_id": kwargs["unit_id"],
            "before": {"task": {"status": "succeeded"}, "unit": {"status": "OK"}},
            "after": {"task": {"status": "failed"}, "unit": {"status": "FAILED"}},
        },
    )

    assert command.main(["--task-id", "13660", "--unit-id", "2627501"]) == 0

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[0]["before"]["task"]["status"] == "succeeded"
    assert lines[0]["after"]["unit"]["status"] == "FAILED"
    assert lines[1] == {
        "group_key": "risk-model:daily",
        "requested_task_id": 13660,
        "requested_unit_id": 2627501,
        "updated": 1,
        "verdict": "PASS",
    }
