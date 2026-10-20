from __future__ import annotations

from datetime import date

import pytest

from src.repositories import fundamental_store
from src.repositories.fundamental_store import FundamentalStore


pytestmark = pytest.mark.unit


def test_fundamental_store_pit_read_selects_vintage_by_as_of(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql: str, params: dict) -> list[dict]:
        captured["sql"] = sql
        captured["params"] = params
        return [
            {
                "ts_code": params["ts_code"],
                "end_date": date(2025, 3, 31),
                "ann_date": date(2025, 4, 30),
                "report_type": "1",
                "n_income": 100,
            }
        ]

    monkeypatch.setattr(fundamental_store, "fetch_all", fake_fetch_all)

    rows = FundamentalStore().list_income_statements(
        ts_code="000001.SZ",
        limit=3,
        as_of_date=date(2025, 5, 1),
    )

    assert rows[0]["ann_date"] == date(2025, 4, 30)
    assert captured["params"] == {"ts_code": "000001.SZ", "as_of_date": date(2025, 5, 1), "limit": 3}
    sql = str(captured["sql"])
    assert "SELECT DISTINCT ON (end_date)" in sql
    assert "ann_date <= :as_of_date" in sql
    assert "COALESCE(update_flag, '') DESC" in sql
    assert "COALESCE(report_type, '') DESC" in sql


def test_fundamental_store_current_latest_read_has_no_as_of_gate(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql: str, params: dict) -> list[dict]:
        captured["sql"] = sql
        captured["params"] = params
        return [
            {
                "ts_code": params["ts_code"],
                "end_date": date(2025, 3, 31),
                "ann_date": date(2025, 5, 15),
                "report_type": "1",
                "n_income": 120,
            }
        ]

    monkeypatch.setattr(fundamental_store, "fetch_all", fake_fetch_all)

    rows = FundamentalStore().list_income_statements(ts_code="000001.SZ", limit=1)

    assert rows[0]["n_income"] == 120
    assert captured["params"] == {"ts_code": "000001.SZ", "limit": 1}
    sql = str(captured["sql"])
    assert "ann_date <= :as_of_date" not in sql
    assert (
        "ORDER BY end_date DESC, COALESCE(update_flag, '') DESC, ann_date DESC, COALESCE(report_type, '') DESC"
        in sql
    )


def test_fundamental_store_upsert_requires_ann_date_and_uses_vintage_key(monkeypatch) -> None:
    executed: dict[str, object] = {}

    class _Session:
        def execute(self, statement, params):
            executed["sql"] = str(statement)
            executed["params"] = params

    class _Scope:
        def __enter__(self):
            return _Session()

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(fundamental_store, "session_scope", lambda: _Scope())

    written = FundamentalStore().upsert_income_statements(
        [
            {"ts_code": "000001.SZ", "end_date": "20250331", "ann_date": "20250430", "report_type": "1", "update_flag": "0"},
            {"ts_code": "000002.SZ", "end_date": "20250331", "ann_date": None, "report_type": "1", "update_flag": "0"},
        ]
    )

    assert written == 1
    assert "ON CONFLICT (ts_code, end_date, ann_date, report_type)" in str(executed["sql"])
    assert executed["params"][0]["ann_date"] == date(2025, 4, 30)
    assert executed["params"][0]["report_type"] == "1"
    assert executed["params"][0]["update_flag"] == "0"
