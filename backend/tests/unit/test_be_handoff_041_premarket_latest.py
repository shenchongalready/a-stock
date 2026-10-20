"""BE-HANDOFF-041: honest premarket latest selection and freshness."""
from __future__ import annotations

import copy
import os
import time
from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.api.operations_routes as operations_routes
import src.services.account.account_report_service as reports
from src.api.auth_dependencies import current_user


pytestmark = pytest.mark.unit

_TODAY = date(2026, 7, 22)


def _user_record(
    report_id: int,
    generated_at: Any,
    *,
    report_date: Any = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": report_id,
        "legacy_report_id": report_id + 1000,
        "user_id": 7,
        "account_id": 3,
        "report_type": "premarket",
        "title": f"user-{report_id}",
        "content_markdown": "# user body",
        "file_path": f"reports/user-{report_id}.md",
        "status": "ACTIVE",
        "generated_at": generated_at,
        "created_at": generated_at,
        "updated_at": generated_at,
        "subject_ts_code": None,
        "sections": [],
        "citations": [],
        "missing_sections": [],
    }
    if report_date is not None:
        row["report_dates"] = {
            "report_date": report_date,
            "market_data_as_of": "2026-07-21",
            "news_cutoff_at": "2026-07-22T07:30:00+08:00",
        }
    return row


def _system_row(
    report_id: int,
    generated_at: Any,
    *,
    report_date: Any = None,
) -> dict[str, Any]:
    sections: list[dict[str, Any]] = []
    if report_date is not None:
        sections.append(
            {
                "key": "report_dates",
                "report_date": report_date,
                "market_data_as_of": "2026-07-21",
                "news_cutoff_at": "2026-07-22T07:30:00+08:00",
            }
        )
    return {
        "id": report_id,
        "family_id": None,
        "user_id": None,
        "account_id": None,
        "portfolio_id": None,
        "report_type": "premarket",
        "title": f"system-{report_id}",
        "content_markdown": "# system body",
        "file_path": f"reports/system-{report_id}.md",
        "status": "ACTIVE",
        "generated_at": generated_at,
        "created_at": generated_at,
        "updated_at": generated_at,
        "subject_ts_code": None,
        "sections": sections,
        "citations": [],
        "confidence": None,
        "model": None,
        "audit_id": None,
        "external_audit_id": None,
        "missing_sections": [],
    }


def _wire_latest(
    monkeypatch: pytest.MonkeyPatch,
    *,
    user: dict[str, Any] | None,
    system: dict[str, Any] | None,
) -> dict[str, Any]:
    calls: dict[str, Any] = {"list": [], "detail": [], "system": []}
    monkeypatch.setattr(reports, "_shanghai_today", lambda: _TODAY)

    def fake_list(user_id: int, **kwargs: Any) -> list[dict[str, Any]]:
        calls["list"].append((user_id, kwargs))
        return [{"id": user["id"]}] if user is not None else []

    def fake_detail(user_id: int, report_id: int) -> dict[str, Any] | None:
        calls["detail"].append((user_id, report_id))
        return copy.deepcopy(user)

    def fake_system(sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        calls["system"].append((sql, params))
        return copy.deepcopy(system)

    monkeypatch.setattr(reports, "list_user_reports", fake_list)
    monkeypatch.setattr(reports, "get_user_report", fake_detail)
    monkeypatch.setattr(reports, "fetch_one", fake_system)
    return calls


def test_shanghai_today_user_is_unconditional_priority(monkeypatch: pytest.MonkeyPatch) -> None:
    # 07-21 16:30Z is 07-22 00:30 in Shanghai.  The newer system candidate
    # must not displace a user report generated on the current Shanghai day.
    user = _user_record(11, datetime(2026, 7, 21, 16, 30, tzinfo=timezone.utc))
    system = _system_row(21, "2026-07-22T08:00:00+08:00")
    calls = _wire_latest(monkeypatch, user=user, system=system)

    result = reports.latest_premarket_report(7, account_id=3)

    assert result["id"] == 11 and result["scope"] == "user"
    assert result["freshness"] == {"status": "fresh", "report_date": "2026-07-22", "stale_days": 0}
    assert calls["system"] == []
    assert calls["list"] == [(7, {"report_type": "premarket", "account_id": 3, "limit": 1})]
    assert calls["detail"] == [(7, 11)]


def test_naive_generated_at_retains_legacy_shanghai_wall_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _user_record(11, datetime(2026, 7, 22, 0, 5))
    system = _system_row(21, "2026-07-22T12:00:00+08:00")
    calls = _wire_latest(monkeypatch, user=user, system=system)

    result = reports.latest_premarket_report(7)

    assert result["id"] == 11 and result["scope"] == "user"
    assert result["freshness"] == {"status": "fresh", "report_date": "2026-07-22", "stale_days": 0}
    assert calls["system"] == []


@pytest.mark.parametrize("system_exists", [True, False])
def test_retracted_detail_is_discarded_after_list_read(
    monkeypatch: pytest.MonkeyPatch,
    system_exists: bool,
) -> None:
    user = _user_record(11, datetime(2026, 7, 22, 8, 0))
    user["status"] = "RETRACTED"
    system = _system_row(21, "2026-07-21T09:00:00+08:00") if system_exists else None
    calls = _wire_latest(monkeypatch, user=user, system=system)

    result = reports.latest_premarket_report(7, account_id=3)

    if system_exists:
        assert result is not None and result["id"] == 21 and result["scope"] == "system"
    else:
        assert result is None
    assert len(calls["system"]) == 1  # retracted today detail may not short-circuit


def test_detail_account_drift_discards_user_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _user_record(11, datetime(2026, 7, 22, 8, 0))
    user["account_id"] = 4
    system = _system_row(21, "2026-07-21T09:00:00+08:00")
    calls = _wire_latest(monkeypatch, user=user, system=system)

    result = reports.latest_premarket_report(7, account_id=3)

    assert result is not None and result["id"] == 21 and result["scope"] == "system"
    assert len(calls["system"]) == 1


@pytest.mark.parametrize(
    ("user_generated", "system_generated", "expected_scope"),
    [
        ("2026-07-21T09:00:00+08:00", "2026-07-20T09:00:00+08:00", "user"),
        ("2026-07-20T09:00:00+08:00", "2026-07-21T09:00:00+08:00", "system"),
        ("2026-07-21T00:00:00Z", "2026-07-21T08:00:00+08:00", "user"),
        ("not-a-time", "2026-07-20T09:00:00+08:00", "system"),
        ("2026-07-20T09:00:00+08:00", "not-a-time", "user"),
        ("not-a-time", None, "user"),
    ],
)
def test_historical_candidates_compare_normalized_instants_with_user_ties(
    monkeypatch: pytest.MonkeyPatch,
    user_generated: Any,
    system_generated: Any,
    expected_scope: str,
) -> None:
    user = _user_record(11, user_generated)
    system = _system_row(21, system_generated)
    calls = _wire_latest(monkeypatch, user=user, system=system)

    result = reports.latest_premarket_report(7, account_id=3)

    assert result["scope"] == expected_scope
    assert len(calls["list"]) == len(calls["detail"]) == len(calls["system"]) == 1
    sql, params = calls["system"][0]
    assert "user_id IS NULL" in sql and "status <> 'RETRACTED'" in sql
    assert "ORDER BY generated_at DESC, id DESC" in sql
    assert "ORDER BY created_at" not in sql and params == {}


@pytest.mark.parametrize("missing_scope", ["user", "system"])
def test_one_sided_candidate_is_returned(
    monkeypatch: pytest.MonkeyPatch,
    missing_scope: str,
) -> None:
    user = None if missing_scope == "user" else _user_record(11, "2026-07-20T09:00:00+08:00")
    system = None if missing_scope == "system" else _system_row(21, "2026-07-20T10:00:00+08:00")
    calls = _wire_latest(monkeypatch, user=user, system=system)

    result = reports.latest_premarket_report(7)

    assert result is not None and result["scope"] != missing_scope
    expected_reads = 2 if user is None else 3
    assert len(calls["list"]) + len(calls["detail"]) + len(calls["system"]) == expected_reads


def test_both_candidates_missing_preserves_not_found_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _wire_latest(monkeypatch, user=None, system=None)
    assert reports.latest_premarket_report(7, account_id=3) is None
    assert len(calls["list"]) == len(calls["system"]) == 1
    assert calls["detail"] == []


def test_both_stale_candidates_return_newer_report_with_honest_age(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _user_record(11, "2026-07-18T09:00:00+08:00", report_date="2026-07-18")
    system = _system_row(21, "2026-07-20T09:00:00+08:00", report_date="2026-07-19")
    _wire_latest(monkeypatch, user=user, system=system)

    result = reports.latest_premarket_report(7)

    assert result["id"] == 21 and result["scope"] == "system"
    assert result["freshness"] == {"status": "stale", "report_date": "2026-07-19", "stale_days": 3}


@pytest.mark.parametrize(
    ("report_date", "generated_at", "expected"),
    [
        ("2026-07-22", "2026-07-20T09:00:00+08:00", {"status": "fresh", "report_date": "2026-07-22", "stale_days": 0}),
        ("2026-07-20", "2026-07-22T09:00:00+08:00", {"status": "stale", "report_date": "2026-07-20", "stale_days": 2}),
        ("bad-date", "2026-07-21T16:30:00Z", {"status": "fresh", "report_date": "2026-07-22", "stale_days": 0}),
        ("20260722", "2026-07-20T09:00:00+08:00", {"status": "stale", "report_date": "2026-07-20", "stale_days": 2}),
        ("2026-W30-3", "2026-07-20T09:00:00+08:00", {"status": "stale", "report_date": "2026-07-20", "stale_days": 2}),
        (" 2026-07-22 ", "2026-07-20T09:00:00+08:00", {"status": "stale", "report_date": "2026-07-20", "stale_days": 2}),
        ("2026-02-30", "2026-07-20T09:00:00+08:00", {"status": "stale", "report_date": "2026-07-20", "stale_days": 2}),
        ("2026-07-23", "2026-07-20T09:00:00+08:00", {"status": "unknown", "report_date": "2026-07-23", "stale_days": None}),
        ("bad-date", "bad-time", {"status": "unknown", "report_date": None, "stale_days": None}),
    ],
)
def test_freshness_prefers_legal_report_date_then_shanghai_generated_date(
    report_date: Any,
    generated_at: Any,
    expected: dict[str, Any],
) -> None:
    source = _user_record(11, generated_at, report_date=report_date)
    source_checksum = copy.deepcopy(source)

    result = reports._with_premarket_freshness(source, today=_TODAY)

    assert result["freshness"] == expected
    assert source == source_checksum
    if expected["status"] == "fresh":
        assert result["freshness"]["stale_days"] == 0  # legal zero must not become null


@pytest.mark.parametrize("process_tz", [None, "UTC", "Pacific/Honolulu", "Asia/Tokyo"])
def test_selection_and_freshness_are_process_timezone_independent(
    monkeypatch: pytest.MonkeyPatch,
    process_tz: str | None,
) -> None:
    previous_tz = os.environ.get("TZ")
    try:
        if process_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = process_tz
        time.tzset()
        user = _user_record(11, "2026-07-21T23:30:00+08:00", report_date="bad-date")
        system = _system_row(21, "2026-07-21T16:00:00Z", report_date="bad-date")
        _wire_latest(monkeypatch, user=user, system=system)
        result = reports.latest_premarket_report(7)
        assert (result["id"], result["scope"], result["freshness"]) == (
            21,
            "system",
            {"status": "fresh", "report_date": "2026-07-22", "stale_days": 0},
        )
    finally:
        if previous_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous_tz
        time.tzset()


def test_user_list_keeps_owner_account_retracted_and_bounded_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update({"sql": sql, "params": params})
        return []

    monkeypatch.setattr(reports, "fetch_all", fake_fetch_all)
    reports.list_user_reports(7, report_type="premarket", account_id=3, limit=1)

    normalized_sql = " ".join(captured["sql"].split())
    assert "user_id = :user_id" in normalized_sql
    assert "account_id = :account_id" in normalized_sql
    assert "status <> 'RETRACTED'" in normalized_sql
    assert "LIMIT :limit" in normalized_sql
    assert captured["params"] == {"user_id": 7, "limit": 1, "report_type": "premarket", "account_id": 3}


def test_http_and_openapi_expose_only_additive_closed_freshness(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = _user_record(11, "2026-07-22T07:30:00+08:00", report_date="2026-07-22")
    raw.update(
        {
            "scope": "user",
            "freshness": {"status": "fresh", "report_date": "2026-07-22", "stale_days": 0},
            "sector_digests": [],
            "sector_digests_meta": {
                "degraded": False,
                "degrade_reasons": [],
                "structural_coverage": {"covered": 0, "total": 12},
                "evidence_backed_coverage": {"covered": 0, "total": 12},
                "llm_omitted": 0,
            },
        }
    )
    expected_old_fields = {key: value for key, value in raw.items() if key != "freshness"}
    monkeypatch.setattr(operations_routes, "latest_premarket_report", lambda *_args, **_kwargs: copy.deepcopy(raw))

    app = FastAPI()
    app.include_router(operations_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    with TestClient(app) as client:
        response = client.get("/reports/premarket/latest", params={"account_id": 3})

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["freshness"] == raw["freshness"]
    assert {key: value for key, value in data.items() if key != "freshness"} == expected_old_fields

    schema = app.openapi()
    detail = schema["components"]["schemas"]["ReportDetail"]["properties"]
    freshness_ref = next(item["$ref"] for item in detail["freshness"]["anyOf"] if "$ref" in item)
    freshness_name = freshness_ref.rsplit("/", 1)[-1]
    freshness_schema = schema["components"]["schemas"][freshness_name]
    assert freshness_schema["additionalProperties"] is False
    assert set(freshness_schema["properties"]) == {"status", "report_date", "stale_days"}
    assert set(freshness_schema["required"]) == {"status", "report_date", "stale_days"}
    assert freshness_schema["properties"]["status"]["enum"] == ["fresh", "stale", "unknown"]
    report_date_schema = next(
        item for item in freshness_schema["properties"]["report_date"]["anyOf"] if item.get("type") == "string"
    )
    assert report_date_schema["pattern"] == r"^\d{4}-\d{2}-\d{2}$"
