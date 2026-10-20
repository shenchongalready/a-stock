from __future__ import annotations

from copy import deepcopy

import pytest
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from src.api import operations_routes
from src.api.auth_dependencies import current_user
from src.infrastructure.responses import success_response
from src.services.account import account_report_service as reports
from src.services.ops.auth_service import CurrentUser

pytestmark = pytest.mark.unit


def _user(user_id: int = 7) -> CurrentUser:
    return CurrentUser(
        id=user_id,
        username=f"user-{user_id}",
        display_name=None,
        email=None,
        role="USER",
        status="ACTIVE",
    )


def _row(
    report_id: int,
    *,
    status: str = "READY",
    report_type: str = "stock_analysis",
    ts_code: str = "000001.SZ",
) -> dict:
    return {
        "id": report_id,
        "legacy_report_id": None,
        "user_id": 7,
        "account_id": None,
        "report_type": report_type,
        "title": f"report-{report_id}",
        "file_path": f"reports/{report_id}.md",
        "status": status,
        "generated_at": "2026-07-19T09:30:00+08:00",
        "created_at": "2026-07-19T09:30:00+08:00",
        "subject_ts_code": ts_code,
    }


def _detail_row(report_id: int, *, status: str = "READY") -> dict:
    return {
        **_row(report_id, status=status),
        "content_markdown": "# private report body",
        "updated_at": "2026-07-19T09:31:00+08:00",
        "sections": [],
        "citations": [],
        "confidence": 0.8,
        "model": "test-model",
        "audit_id": "audit-1",
        "external_audit_id": None,
        "missing_sections": [],
        "retracted_at": "2026-07-19T10:00:00+08:00" if status == "RETRACTED" else None,
        "retracted_reason": "governance withdrawal" if status == "RETRACTED" else None,
    }


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(operations_routes.router)
    app.dependency_overrides[current_user] = _user
    return TestClient(app)


def test_default_omitted_and_explicit_false_are_old_bytes_and_zero_detail_reads(monkeypatch):
    source = [_row(11), _row(10)]
    reads = {"list": 0, "detail": 0}

    def fake_fetch_all(sql, params=None):
        reads["list"] += 1
        return source

    def forbidden_detail(*args, **kwargs):
        reads["detail"] += 1
        pytest.fail("default report list must not read detail")

    monkeypatch.setattr(reports, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(reports, "fetch_one", forbidden_detail)

    with _client() as client:
        omitted = client.get("/reports")
        explicit_false = client.get("/reports", params={"include_first_detail": "false"})

    old_bytes = JSONResponse(content=jsonable_encoder(success_response(data=source))).body
    assert omitted.status_code == 200 and explicit_false.status_code == 200
    assert omitted.content == explicit_false.content == old_bytes
    assert reads == {"list": 2, "detail": 0}
    assert all("initial_detail" not in row for row in source)


def test_query_counts_false_empty_and_nonempty_are_one_one_two(monkeypatch):
    reads: list[str] = []
    source = [_row(21)]

    monkeypatch.setattr(
        reports,
        "fetch_all",
        lambda sql, params=None: reads.append("list") or source,
    )
    monkeypatch.setattr(
        reports,
        "fetch_one",
        lambda sql, params=None: reads.append("detail") or _detail_row(21),
    )

    reports.list_user_reports_with_first_detail(7, include_first_detail=False)
    assert reads == ["list"]

    reads.clear()
    monkeypatch.setattr(reports, "fetch_all", lambda sql, params=None: reads.append("list") or [])
    assert reports.list_user_reports_with_first_detail(7, include_first_detail=True) == []
    assert reads == ["list"]

    reads.clear()
    monkeypatch.setattr(
        reports,
        "fetch_all",
        lambda sql, params=None: reads.append("list") or source,
    )
    bundled = reports.list_user_reports_with_first_detail(7, include_first_detail=True)
    assert reads == ["list", "detail"]
    assert bundled[0]["initial_detail"]["id"] == 21


def test_limit_50_attaches_only_first_and_does_not_mutate_source(monkeypatch):
    source = [_row(report_id) for report_id in range(100, 50, -1)]
    before = deepcopy(source)
    captured: dict = {}
    reads: list[str] = []

    def fake_fetch_all(sql, params=None):
        reads.append("list")
        captured["list_params"] = params
        return source

    def fake_fetch_one(sql, params=None):
        reads.append("detail")
        captured["detail_params"] = params
        return _detail_row(100)

    monkeypatch.setattr(reports, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(reports, "fetch_one", fake_fetch_one)

    bundled = reports.list_user_reports_with_first_detail(
        7,
        limit=50,
        include_first_detail=True,
    )

    assert reads == ["list", "detail"]
    assert captured["list_params"]["limit"] == 50
    assert captured["detail_params"] == {"report_id": 100, "user_id": 7}
    assert len(bundled) == 50 and bundled is not source
    assert bundled[0] is not source[0]
    assert bundled[0]["initial_detail"]["id"] == bundled[0]["id"] == 100
    assert all("initial_detail" not in row for row in bundled[1:])
    assert source == before


def test_stock_filters_and_limit_one_are_preserved(monkeypatch):
    captured: dict = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return [_row(31)]

    monkeypatch.setattr(reports, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(reports, "fetch_one", lambda sql, params=None: _detail_row(31))

    bundled = reports.list_user_reports_with_first_detail(
        7,
        report_type="stock_analysis",
        ts_code="000001.sz",
        limit=1,
        include_first_detail=True,
    )

    assert "user_id = :user_id" in captured["sql"]
    assert "report_type = :report_type" in captured["sql"]
    assert "UPPER(subject_ts_code) = :ts_code" in captured["sql"]
    assert "ORDER BY generated_at DESC, id DESC" in captured["sql"]
    assert captured["params"] == {
        "user_id": 7,
        "limit": 1,
        "report_type": "stock_analysis",
        "ts_code": "000001.SZ",
    }
    assert bundled[0]["initial_detail"]["id"] == bundled[0]["id"] == 31


def test_owner_predicate_and_concurrent_detail_disappearance_fail_closed(monkeypatch):
    source = [_row(41)]
    captured: dict = {}

    monkeypatch.setattr(reports, "fetch_all", lambda sql, params=None: source)

    def missing_detail(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return None

    monkeypatch.setattr(reports, "fetch_one", missing_detail)

    bundled = reports.list_user_reports_with_first_detail(7, include_first_detail=True)

    assert bundled is source
    assert "WHERE id = :report_id AND user_id = :user_id" in captured["sql"]
    assert captured["params"] == {"report_id": 41, "user_id": 7}
    assert "initial_detail" not in bundled[0]


def test_default_retracted_filter_and_explicit_retracted_tombstone(monkeypatch):
    captured: list[tuple[str, dict]] = []

    def default_rows(sql, params=None):
        captured.append((sql, params or {}))
        return []

    monkeypatch.setattr(reports, "fetch_all", default_rows)
    assert reports.list_user_reports_with_first_detail(7, include_first_detail=True) == []
    assert "status <> 'RETRACTED'" in captured[0][0]

    captured.clear()

    def retracted_rows(sql, params=None):
        captured.append((sql, params or {}))
        return [_row(51, status="RETRACTED")]

    monkeypatch.setattr(reports, "fetch_all", retracted_rows)
    monkeypatch.setattr(reports, "fetch_one", lambda sql, params=None: _detail_row(51, status="RETRACTED"))

    bundled = reports.list_user_reports_with_first_detail(
        7,
        status="RETRACTED",
        include_first_detail=True,
    )

    assert "status = :status" in captured[0][0]
    assert "status <> 'RETRACTED'" not in captured[0][0]
    detail = bundled[0]["initial_detail"]
    assert detail["status"] == "RETRACTED"
    assert detail["content_markdown"] is None and detail["file_path"] is None
    assert detail["sections"] == [] and detail["citations"] == []
    assert detail["retracted_at"] == "2026-07-19T10:00:00+08:00"
    assert detail["retracted_reason"] == "governance withdrawal"


def test_openapi_has_opt_in_union_and_non_recursive_k12_detail_schema():
    from src.main import app

    schema = app.openapi()
    report_get = schema["paths"]["/reports"]["get"]
    parameter = next(item for item in report_get["parameters"] if item["name"] == "include_first_detail")
    assert parameter["required"] is False
    assert parameter["schema"] == {
        "type": "boolean",
        "default": False,
        "title": "Include First Detail",
    }

    response_schema = next(iter(report_get["responses"]["200"]["content"].values()))["schema"]
    envelope_name = response_schema["$ref"].rsplit("/", 1)[-1]
    items = schema["components"]["schemas"][envelope_name]["properties"]["data"]["items"]
    assert items["anyOf"] == [
        {"$ref": "#/components/schemas/ReportRow"},
        {"$ref": "#/components/schemas/ReportRowWithInitialDetail"},
    ]

    base_properties = schema["components"]["schemas"]["ReportRow"]["properties"]
    detail_properties = schema["components"]["schemas"]["ReportDetail"]["properties"]
    opt_in_properties = schema["components"]["schemas"]["ReportRowWithInitialDetail"]["properties"]
    assert "initial_detail" not in base_properties
    assert "initial_detail" not in detail_properties
    assert opt_in_properties["initial_detail"] == {"$ref": "#/components/schemas/ReportDetail"}
    assert {item["type"] for item in detail_properties["content_markdown"]["anyOf"]} == {
        "string",
        "null",
    }
    assert "retracted_at" in detail_properties and "retracted_reason" in detail_properties
