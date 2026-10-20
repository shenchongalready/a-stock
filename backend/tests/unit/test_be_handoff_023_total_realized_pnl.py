"""BE-HANDOFF-023: decision-journal exposes the true FILLED realized-PnL sum."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import decision_journal_routes
from src.api.auth_dependencies import current_user
from src.services.ops import decision_journal_service as journal


pytestmark = pytest.mark.unit


def _row(
    *,
    user_id: int = 7,
    ts_code: str = "600519.SH",
    created_at: str = "2026-07-15",
    status: str = "FILLED",
    realized_pnl: Decimal | None = None,
) -> dict[str, Any]:
    return {
        "user_id": user_id,
        "ts_code": ts_code,
        "created_at": date.fromisoformat(created_at),
        "status": status,
        "realized_pnl": realized_pnl,
    }


def _install_summary_fixture(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any]],
) -> list[tuple[str, str, dict[str, Any]]]:
    calls: list[tuple[str, str, dict[str, Any]]] = []

    def selected(params: dict[str, Any]) -> list[dict[str, Any]]:
        filtered = [row for row in rows if row["user_id"] == params["user_id"]]
        if "ts_code" in params:
            filtered = [row for row in filtered if row["ts_code"] == params["ts_code"]]
        if "start_date" in params:
            start = date.fromisoformat(params["start_date"])
            filtered = [row for row in filtered if row["created_at"] >= start]
        if "end_date" in params:
            end = date.fromisoformat(params["end_date"])
            filtered = [row for row in filtered if row["created_at"] <= end]
        return filtered

    def fake_fetch_one(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        calls.append(("one", sql, dict(params)))
        matched = selected(params)
        filled = [row for row in matched if row["status"] == "FILLED"]
        calculated = [row["realized_pnl"] for row in filled if row["realized_pnl"] is not None]
        return {
            "total_plans": len(matched),
            "filled_plans": len(filled),
            "profitable_filled_plans": sum(value > 0 for value in calculated),
            "avg_realized_pnl": sum(calculated) / len(calculated) if calculated else None,
            "total_realized_pnl": sum(calculated) if calculated else None,
        }

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append(("all", sql, dict(params)))
        return []

    monkeypatch.setattr(journal, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(journal, "fetch_all", fake_fetch_all)
    return calls


def test_total_realized_pnl_is_true_filled_sum_and_ignores_dirty_other_statuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _row(realized_pnl=Decimal("120.25")),
        _row(realized_pnl=Decimal("-20.25")),
        _row(realized_pnl=Decimal("0")),
        _row(realized_pnl=None),
        _row(status="DRAFT", realized_pnl=Decimal("9000")),
        _row(status="ACTIVE", realized_pnl=Decimal("-8000")),
        _row(status="EXPIRED", realized_pnl=Decimal("7000")),
    ]
    _install_summary_fixture(monkeypatch, rows)

    result = journal.decision_journal(7)

    assert result["summary"]["total_realized_pnl"] == Decimal("100.00")
    assert result["summary"]["filled_plans"] == 4
    assert result["summary"]["avg_realized_pnl"] == Decimal("100.00") / 3


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([_row(status="DRAFT", realized_pnl=Decimal("10"))], None),
        ([_row(realized_pnl=None), _row(realized_pnl=None)], None),
        ([_row(realized_pnl=Decimal("75")), _row(realized_pnl=Decimal("-75"))], Decimal("0")),
        ([_row(realized_pnl=Decimal("0"))], Decimal("0")),
    ],
    ids=("no-filled", "all-filled-null", "offset-to-zero", "legitimate-zero"),
)
def test_total_realized_pnl_preserves_null_and_zero_semantics(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any]],
    expected: Decimal | None,
) -> None:
    _install_summary_fixture(monkeypatch, rows)

    actual = journal.decision_journal(7)["summary"]["total_realized_pnl"]

    assert actual == expected
    if expected == 0:
        assert actual is not None


def test_total_realized_pnl_reuses_tenant_symbol_and_date_filters_and_three_queries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _row(realized_pnl=Decimal("25"), created_at="2026-07-10"),
        _row(realized_pnl=Decimal("15"), created_at="2026-07-20"),
        _row(realized_pnl=Decimal("1000"), user_id=8),
        _row(realized_pnl=Decimal("2000"), ts_code="000001.SZ"),
        _row(realized_pnl=Decimal("3000"), created_at="2026-07-09"),
        _row(realized_pnl=Decimal("4000"), created_at="2026-07-21"),
    ]
    calls = _install_summary_fixture(monkeypatch, rows)

    result = journal.decision_journal(
        7,
        ts_code="600519.sh",
        start_date="2026-07-10",
        end_date="2026-07-20",
    )

    assert result["summary"]["total_realized_pnl"] == Decimal("40")
    assert len(calls) == 3
    assert [kind for kind, _, _ in calls] == ["one", "all", "all"]
    summary_sql, params = calls[0][1], calls[0][2]
    assert "SUM(realized_pnl) FILTER (WHERE status = 'FILLED') AS total_realized_pnl" in summary_sql
    assert "user_id = :user_id" in summary_sql
    assert "ts_code = :ts_code" in summary_sql
    assert "created_at >= CAST(:start_date AS timestamp)" in summary_sql
    assert "created_at < CAST(:end_date AS timestamp) + INTERVAL '1 day'" in summary_sql
    assert params == {
        "user_id": 7,
        "ts_code": "600519.SH",
        "start_date": "2026-07-10",
        "end_date": "2026-07-20",
    }
    assert "SUM(realized_pnl) AS total_realized_pnl" in calls[1][1]


def test_http_decision_journal_adds_only_total_realized_pnl_to_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline_summary = {
        "total_plans": 2,
        "filled_plans": 1,
        "profitable_filled_plans": 1,
        "avg_realized_pnl": 12.5,
        "advice_win_rate": 1.0,
        "adoption_rate": 0.5,
    }
    service_result = {
        "summary": {**baseline_summary, "total_realized_pnl": 12.5},
        "compliance": 0.5,
        "by_symbol": [],
        "recent": [],
    }
    monkeypatch.setattr(decision_journal_routes.service, "decision_journal", lambda *args, **kwargs: service_result)

    app = FastAPI()
    app.include_router(decision_journal_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    response = TestClient(app).get("/decision-journal")

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"success", "message", "data"}
    assert payload["data"] == service_result
    summary = dict(payload["data"]["summary"])
    assert summary.pop("total_realized_pnl") == 12.5
    assert summary == baseline_summary
