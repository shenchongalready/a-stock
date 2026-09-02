from __future__ import annotations

import json
from contextlib import contextmanager
from copy import deepcopy

import pytest

from scripts import recover_stale_data_sync_units as command
from src.services.data_sync import data_sync_unit_service as units


pytestmark = pytest.mark.unit


def _row(unit_id: int, *, group_key: str = "risk-model:daily", status: str = "RUNNING") -> dict:
    return {
        "id": unit_id,
        "group_key": group_key,
        "task_run_id": 99,
        "window_start": "2026-07-17",
        "window_end": "2026-07-17",
        "status": status,
        "attempt_count": 2,
        "max_attempts": 3,
        "error_code": "OLD_REASON",
        "error_summary": "preserve this reason",
        "locked_at": "old-lock",
        "heartbeat_at": "old-heartbeat",
        "started_at": "old-start",
        "finished_at": None,
        "updated_at": "old-update",
    }


class _Rows:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    def mappings(self) -> _Rows:
        return self

    def __iter__(self):
        return iter(self.rows)


class _Session:
    def __init__(self, before: list[dict]):
        self.before = before
        self.calls: list[tuple[str, dict]] = []

    def execute(self, statement, params):
        sql = str(statement)
        self.calls.append((sql, deepcopy(params)))
        selected = [
            deepcopy(row) for row in self.before if row["id"] in params["unit_ids"]
        ]
        if sql.lstrip().startswith("SELECT"):
            return _Rows(selected)
        after = []
        for row in selected:
            if row["group_key"] == params["group_key"] and row["status"] == "RUNNING":
                row["status"] = "STALE"
                row["locked_at"] = None
                row["heartbeat_at"] = None
                row["updated_at"] = "new-update"
                after.append(row)
        return _Rows(after)


def _session_scope(session: _Session):
    @contextmanager
    def scope():
        yield session

    return scope


def test_exact_recovery_preserves_attempt_reason_and_unlisted_unit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _Session([_row(11), _row(22), _row(33)])
    monkeypatch.setattr(units, "session_scope", _session_scope(session))

    result = units.mark_running_units_stale(
        [22, 11],
        group_key="risk-model:daily",
    )

    assert [item["unit_id"] for item in result] == [22, 11]
    assert all(item["after"]["status"] == "STALE" for item in result)
    for item in result:
        assert item["after"]["attempt_count"] == item["before"]["attempt_count"]
        assert item["after"]["error_code"] == item["before"]["error_code"]
        assert item["after"]["error_summary"] == item["before"]["error_summary"]
    assert session.calls[1][1]["unit_ids"] == [22, 11]
    assert "id = ANY(:unit_ids)" in session.calls[1][0]
    assert 33 not in session.calls[1][1]["unit_ids"]


@pytest.mark.parametrize(
    "rows,requested,error_fragment",
    [
        ([_row(11)], [11, 22], "missing"),
        ([_row(11, group_key="other")], [11], "wrong_group"),
        ([_row(11, status="OK")], [11], "not_running"),
    ],
)
def test_exact_recovery_rejects_the_whole_set_before_update(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict],
    requested: list[int],
    error_fragment: str,
) -> None:
    session = _Session(rows)
    monkeypatch.setattr(units, "session_scope", _session_scope(session))

    with pytest.raises(units.StaleUnitRecoveryError, match=error_fragment):
        units.mark_running_units_stale(requested, group_key="risk-model:daily")

    assert len(session.calls) == 1


def test_stale_units_are_reclaimable_without_group_wide_recovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql, params):
        captured.update(sql=str(sql), params=params)
        return []

    monkeypatch.setattr(units, "fetch_all", fake_fetch_all)

    units.claim_sync_units(group_key="risk-model:daily", limit=1, task_run_id=7)

    assert "status IN ('PENDING', 'FAILED', 'STALE')" in captured["sql"]
    assert "status = 'STALE' OR attempt_count < max_attempts" in captured["sql"]
    assert captured["params"] == {
        "group_key": "risk-model:daily",
        "limit": 1,
        "task_run_id": 7,
    }


def test_command_emits_before_after_for_exact_ids(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seen: dict[str, object] = {}

    def recover(unit_ids, *, group_key):
        seen.update(unit_ids=unit_ids, group_key=group_key)
        return [
            {
                "unit_id": unit_id,
                "before": _row(unit_id),
                "after": {**_row(unit_id), "status": "STALE"},
            }
            for unit_id in unit_ids
        ]

    monkeypatch.setattr(command, "mark_running_units_stale", recover)

    assert command.main(["--unit-id", "22", "--unit-id", "11"]) == 0

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert seen == {"unit_ids": [22, 11], "group_key": "risk-model:daily"}
    assert [line["unit_id"] for line in lines[:-1]] == [22, 11]
    assert all(line["before"]["status"] == "RUNNING" for line in lines[:-1])
    assert all(line["after"]["status"] == "STALE" for line in lines[:-1])
    assert lines[-1] == {
        "group_key": "risk-model:daily",
        "requested_unit_ids": [22, 11],
        "updated": 2,
        "verdict": "PASS",
    }
