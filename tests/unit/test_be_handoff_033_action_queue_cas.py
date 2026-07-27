from __future__ import annotations

import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import alert_rule_routes
from src.api.auth_dependencies import current_user
from src.services import alert_rule_service
from src.services.alert_rule import action_state, queue
from src.services.alert_rule.action_state import ActionQueueStateConflict
from src.services.ops.auth_service import CurrentUser


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
USER = CurrentUser(
    id=7,
    username="owner",
    display_name=None,
    email=None,
    role="USER",
    status="ACTIVE",
)


def _row(status: str = "PENDING", *, user_id: int = 7) -> dict[str, Any]:
    acked_at = "2026-07-21T09:01:00" if status == "ACKED" else None
    resolved_at = "2026-07-21T09:02:00" if status in {"DONE", "DISMISSED"} else None
    return {
        "id": 41,
        "user_id": user_id,
        "source_type": "ALERT",
        "source_id": 9,
        "ts_code": "600519.SH",
        "action": "REVIEW",
        "priority": 10,
        "status": status,
        "payload": {},
        "acked_at": acked_at,
        "resolved_at": resolved_at,
        "created_at": "2026-07-21T09:00:00",
        "updated_at": acked_at or resolved_at or "2026-07-21T09:00:00",
    }


def _checksum(row: dict[str, Any] | None) -> str:
    return json.dumps(row, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


@dataclass
class _Call:
    kind: str
    sql: str
    params: dict[str, Any]


class _AtomicActionStore:
    def __init__(self, row: dict[str, Any] | None) -> None:
        self.row = copy.deepcopy(row)
        self.calls: list[_Call] = []
        self.transitions: list[str] = []
        self._lock = threading.Lock()
        self._clock = 0

    def cas(self, sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            self.calls.append(_Call("dml", sql, dict(params)))
            row = self.row
            if row is None:
                return None
            if int(row["id"]) != int(params["action_id"]):
                return None
            if int(row["user_id"]) != int(params["user_id"]):
                return None
            requested = str(params["status"])
            current = str(row["status"])
            allowed = current == "PENDING" if requested == "ACKED" else current in {"PENDING", "ACKED"}
            if not allowed:
                return None
            self._clock += 1
            timestamp = f"2026-07-21T10:00:{self._clock:02d}"
            row["status"] = requested
            self.transitions.append(requested)
            row["updated_at"] = timestamp
            if requested == "ACKED":
                row["acked_at"] = timestamp
            else:
                row["resolved_at"] = timestamp
            return copy.deepcopy(row)

    def owned(self, sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            self.calls.append(_Call("select", sql, dict(params)))
            if self.row is None:
                return None
            if int(self.row["id"]) != int(params["action_id"]):
                return None
            if int(self.row["user_id"]) != int(params["user_id"]):
                return None
            return copy.deepcopy(self.row)

    @property
    def dml_calls(self) -> list[_Call]:
        return [call for call in self.calls if call.kind == "dml"]

    @property
    def select_calls(self) -> list[_Call]:
        return [call for call in self.calls if call.kind == "select"]


def _bind_store(monkeypatch: pytest.MonkeyPatch, store: _AtomicActionStore) -> None:
    monkeypatch.setattr(action_state, "fetch_one_returning", store.cas)
    monkeypatch.setattr(action_state, "fetch_one", store.owned)


def _request(
    user_id: int,
    action_id: int,
    requested_status: str,
) -> dict[str, Any]:
    if requested_status == "ACKED":
        return action_state.ack_action_queue(user_id, action_id)
    return action_state.resolve_action_queue(user_id, action_id, requested_status)


@pytest.mark.parametrize(
    ("current", "requested", "outcome"),
    [
        ("PENDING", "ACKED", "transition"),
        ("PENDING", "DONE", "transition"),
        ("PENDING", "DISMISSED", "transition"),
        ("ACKED", "ACKED", "idempotent"),
        ("ACKED", "DONE", "transition"),
        ("ACKED", "DISMISSED", "transition"),
        ("DONE", "ACKED", "conflict"),
        ("DONE", "DONE", "idempotent"),
        ("DONE", "DISMISSED", "conflict"),
        ("DISMISSED", "ACKED", "conflict"),
        ("DISMISSED", "DONE", "conflict"),
        ("DISMISSED", "DISMISSED", "idempotent"),
    ],
)
def test_serial_state_matrix(
    monkeypatch: pytest.MonkeyPatch,
    current: str,
    requested: str,
    outcome: str,
) -> None:
    store = _AtomicActionStore(_row(current))
    _bind_store(monkeypatch, store)
    before = _checksum(store.row)

    if outcome == "conflict":
        with pytest.raises(ActionQueueStateConflict) as captured:
            _request(7, 41, requested)
        assert captured.value.detail() == {
            "code": "ACTION_QUEUE_STATE_CONFLICT",
            "action_id": 41,
            "current_status": current,
            "requested_status": requested,
        }
    else:
        result = _request(7, 41, requested)
        assert result["status"] == requested

    assert len(store.dml_calls) == 1
    if outcome == "transition":
        assert store.select_calls == []
        assert _checksum(store.row) != before
    else:
        assert len(store.select_calls) == 1
        assert _checksum(store.row) == before


def test_cas_sql_and_query_sequence_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _AtomicActionStore(_row("PENDING"))
    _bind_store(monkeypatch, store)

    result = action_state.ack_action_queue(7, 41)

    assert result["status"] == "ACKED"
    assert [call.kind for call in store.calls] == ["dml"]
    sql = " ".join(store.dml_calls[0].sql.split())
    assert "UPDATE action_queue" in sql and "RETURNING *" in sql
    assert "id = :action_id" in sql and "user_id = :user_id" in sql
    assert "status = 'PENDING'" in sql
    assert "acked_at = now()" in sql and "updated_at = now()" in sql

    replay_before = _checksum(store.row)
    replay = action_state.ack_action_queue(7, 41)
    assert replay["status"] == "ACKED"
    assert [call.kind for call in store.calls[-2:]] == ["dml", "select"]
    assert _checksum(store.row) == replay_before


def test_resolve_sql_accepts_only_open_states(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _AtomicActionStore(_row("ACKED"))
    _bind_store(monkeypatch, store)
    original_acked_at = store.row["acked_at"]

    result = action_state.resolve_action_queue(7, 41, "dismissed")

    sql = " ".join(store.dml_calls[0].sql.split())
    assert "status IN ('PENDING', 'ACKED')" in sql
    assert "resolved_at = now()" in sql and "updated_at = now()" in sql
    assert result["status"] == "DISMISSED"
    assert result["acked_at"] == original_acked_at


@pytest.mark.parametrize("invalid", ["", "ACKED", "PENDING", "unknown"])
def test_invalid_resolve_status_is_400_class_and_zero_sql(
    monkeypatch: pytest.MonkeyPatch,
    invalid: str,
) -> None:
    store = _AtomicActionStore(_row("PENDING"))
    _bind_store(monkeypatch, store)

    with pytest.raises(ValueError, match="status must be DONE or DISMISSED"):
        action_state.resolve_action_queue(7, 41, invalid)
    assert store.calls == []


def test_missing_and_non_owner_are_identical_404_and_zero_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AtomicActionStore(_row("PENDING", user_id=8))
    _bind_store(monkeypatch, store)
    before = _checksum(store.row)

    with pytest.raises(LookupError, match="action queue item 41 not found"):
        action_state.ack_action_queue(7, 41)
    assert [call.kind for call in store.calls] == ["dml", "select"]
    assert _checksum(store.row) == before

    missing = _AtomicActionStore(None)
    _bind_store(monkeypatch, missing)
    with pytest.raises(LookupError, match="action queue item 41 not found"):
        action_state.ack_action_queue(7, 41)
    assert [call.kind for call in missing.calls] == ["dml", "select"]


@pytest.mark.parametrize(
    ("left", "right", "expected_terminal"),
    [
        ("ACKED", "DONE", "DONE"),
        ("ACKED", "DISMISSED", "DISMISSED"),
        ("DONE", "DISMISSED", None),
    ],
)
def test_concurrent_matrix_never_reopens_or_overwrites_terminal(
    monkeypatch: pytest.MonkeyPatch,
    left: str,
    right: str,
    expected_terminal: str | None,
) -> None:
    store = _AtomicActionStore(_row("PENDING"))
    _bind_store(monkeypatch, store)
    barrier = threading.Barrier(2)

    def run(requested: str) -> tuple[str, str]:
        barrier.wait()
        try:
            result = _request(7, 41, requested)
            return "ok", str(result["status"])
        except ActionQueueStateConflict as exc:
            return "conflict", exc.current_status

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(run, (left, right)))

    final_status = str(store.row["status"])
    assert final_status in {"DONE", "DISMISSED"}
    if expected_terminal is not None:
        assert final_status == expected_terminal
    assert all(kind in {"ok", "conflict"} for kind, _status in outcomes)
    first_terminal = next(
        index for index, status in enumerate(store.transitions) if status in {"DONE", "DISMISSED"}
    )
    assert "ACKED" not in store.transitions[first_terminal + 1 :]
    terminal_writes = [
        call for call in store.dml_calls if call.params["status"] in {"DONE", "DISMISSED"}
    ]
    assert len(terminal_writes) in {1, 2}


def test_late_ack_cannot_change_terminal_checksum_or_timestamps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AtomicActionStore(_row("PENDING"))
    _bind_store(monkeypatch, store)
    action_state.resolve_action_queue(7, 41, "DONE")
    before = _checksum(store.row)

    with pytest.raises(ActionQueueStateConflict):
        action_state.ack_action_queue(7, 41)

    assert _checksum(store.row) == before
    assert store.row["status"] == "DONE"


def test_facade_signatures_delegate_to_action_state_and_sync_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AtomicActionStore(_row("PENDING"))
    monkeypatch.setattr(alert_rule_service, "fetch_one_returning", store.cas)
    monkeypatch.setattr(alert_rule_service, "fetch_one", store.owned)

    acked = alert_rule_service.ack_action_queue(7, 41)
    done = alert_rule_service.resolve_action_queue(7, 41, "DONE")

    assert acked["status"] == "ACKED" and done["status"] == "DONE"
    assert [call.kind for call in store.calls] == ["dml", "dml"]


def test_terminal_leaves_lifecycle_group_and_replay_does_not_restore_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AtomicActionStore(_row("PENDING"))
    _bind_store(monkeypatch, store)

    def grouped_rows(sql: str, _params: dict[str, Any]) -> list[dict[str, Any]]:
        if "FROM action_queue" in sql:
            return [copy.deepcopy(store.row)] if store.row["status"] in {"PENDING", "ACKED"} else []
        return []

    monkeypatch.setattr(queue, "fetch_all", grouped_rows)
    before = queue.list_action_queue_grouped(7)
    action_state.resolve_action_queue(7, 41, "DONE")
    after = queue.list_action_queue_grouped(7)
    replay = action_state.resolve_action_queue(7, 41, "DONE")
    after_replay = queue.list_action_queue_grouped(7)

    assert next(group for group in before["groups"] if group["key"] == "ALERT")["count"] == 1
    assert next(group for group in after["groups"] if group["key"] == "ALERT")["count"] == 0
    assert after_replay == after and replay["status"] == "DONE"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(alert_rule_routes.router)
    app.dependency_overrides[current_user] = lambda: USER
    return TestClient(app)


def test_http_200_envelopes_are_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    row = _row("ACKED")
    monkeypatch.setattr(alert_rule_routes.service, "ack_action_queue", lambda *_args: row)
    monkeypatch.setattr(alert_rule_routes.service, "resolve_action_queue", lambda *_args: {**row, "status": "DONE"})
    client = _client()

    ack = client.post("/action-queue/41/ack")
    resolved = client.post("/action-queue/41/resolve", json={"status": "DONE"})

    assert ack.status_code == 200
    assert ack.json() == {"success": True, "message": "action acknowledged", "data": row}
    assert resolved.status_code == 200
    assert resolved.json() == {
        "success": True,
        "message": "action resolved",
        "data": {**row, "status": "DONE"},
    }


def test_http_idempotent_replay_returns_current_row_without_timestamp_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _AtomicActionStore(_row("DONE"))
    monkeypatch.setattr(alert_rule_service, "fetch_one_returning", store.cas)
    monkeypatch.setattr(alert_rule_service, "fetch_one", store.owned)
    before = _checksum(store.row)

    response = _client().post("/action-queue/41/resolve", json={"status": "DONE"})

    assert response.status_code == 200
    assert response.json()["data"] == store.row
    assert _checksum(store.row) == before
    assert [call.kind for call in store.calls] == ["dml", "select"]


@pytest.mark.parametrize("endpoint", ["ack", "resolve"])
def test_http_409_detail_is_exact(
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str,
) -> None:
    conflict = ActionQueueStateConflict(
        action_id=41,
        current_status="DONE",
        requested_status="ACKED" if endpoint == "ack" else "DISMISSED",
    )
    monkeypatch.setattr(
        alert_rule_routes.service,
        f"{endpoint}_action_queue" if endpoint == "ack" else "resolve_action_queue",
        lambda *_args: (_ for _ in ()).throw(conflict),
    )
    client = _client()
    response = (
        client.post("/action-queue/41/ack")
        if endpoint == "ack"
        else client.post("/action-queue/41/resolve", json={"status": "DISMISSED"})
    )

    assert response.status_code == 409
    assert response.json() == {"detail": conflict.detail()}


@pytest.mark.parametrize("endpoint", ["ack", "resolve"])
def test_http_404_is_identical_for_missing_or_non_owner(
    monkeypatch: pytest.MonkeyPatch,
    endpoint: str,
) -> None:
    target = "ack_action_queue" if endpoint == "ack" else "resolve_action_queue"
    monkeypatch.setattr(
        alert_rule_routes.service,
        target,
        lambda *_args: (_ for _ in ()).throw(LookupError("action queue item 41 not found")),
    )
    client = _client()
    response = (
        client.post("/action-queue/41/ack")
        if endpoint == "ack"
        else client.post("/action-queue/41/resolve", json={"status": "DONE"})
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "action queue item 41 not found"}


@pytest.mark.parametrize("invalid", ["PENDING", "", "unknown"])
def test_http_invalid_resolve_status_stays_400(
    monkeypatch: pytest.MonkeyPatch,
    invalid: str,
) -> None:
    monkeypatch.setattr(
        alert_rule_routes.service,
        "resolve_action_queue",
        lambda *_args: (_ for _ in ()).throw(ValueError("status must be DONE or DISMISSED")),
    )

    response = _client().post("/action-queue/41/resolve", json={"status": invalid})

    assert response.status_code == 400
    assert response.json() == {"detail": "status must be DONE or DISMISSED"}


def test_state_logic_is_moved_out_of_queue_and_source_guarded() -> None:
    queue_source = (ROOT / "src/services/alert_rule/queue.py").read_text(encoding="utf-8")
    state_source = (ROOT / "src/services/alert_rule/action_state.py").read_text(encoding="utf-8")

    assert len(queue_source.splitlines()) < 300
    assert "def ack_action_queue" not in queue_source
    assert "def resolve_action_queue" not in queue_source
    assert "def _update_action_status" not in queue_source
    assert state_source.count("UPDATE action_queue") == 2
    assert "AND user_id = :user_id" in state_source
    assert "AND status = 'PENDING'" in state_source
    assert "AND status IN ('PENDING', 'ACKED')" in state_source
    assert state_source.index("fetch_one_returning(") < state_source.index("current = fetch_one(")
