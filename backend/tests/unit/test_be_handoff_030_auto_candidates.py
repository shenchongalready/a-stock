"""BE-HANDOFF-030 ADMIN AUTO theme candidate contract gates."""

from __future__ import annotations

import copy
import inspect
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.params import Depends as DependsParam
from fastapi.testclient import TestClient

import src.api.theme_routes as routes
import src.services.ops.theme_auto_candidate_service as candidates
import src.services.ops.theme_service as themes
from src.api.auth_dependencies import admin_user, current_user


pytestmark = pytest.mark.unit


_ROW_KEYS = {
    "id",
    "family_id",
    "user_id",
    "slug",
    "name",
    "name_en",
    "category",
    "parent_id",
    "kind",
    "description",
    "sort_order",
    "status",
    "evidence",
    "created_at",
    "updated_at",
    "member_count",
    "avg_pct_chg",
}


def _row(theme_id: int, *, status: str = "ACTIVE", kind: str = "AUTO", user_id: int | None = None) -> dict[str, Any]:
    return {
        "id": theme_id,
        "family_id": None,
        "user_id": user_id,
        "slug": f"auto-{theme_id}",
        "name": f"候选 {theme_id}",
        "name_en": None,
        "category": "产业",
        "parent_id": None,
        "kind": kind,
        "description": None,
        "sort_order": 100,
        "status": status,
        "evidence": {"cluster_key": f"cluster-{theme_id}"},
        "created_at": "2026-07-21T09:00:00+08:00",
        "updated_at": "2026-07-21T09:00:00+08:00",
    }


def _client(user: SimpleNamespace) -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[current_user] = lambda: user
    return TestClient(app)


def test_admin_dependency_is_wired_before_candidate_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    deps = [
        param.default.dependency
        for param in inspect.signature(routes.admin_list_auto_theme_candidates_api).parameters.values()
        if isinstance(param.default, DependsParam)
    ]
    assert admin_user in deps

    called = False

    def forbidden_handler(**_kwargs: Any) -> dict[str, Any]:
        nonlocal called
        called = True
        raise AssertionError("candidate handler must not run for USER")

    monkeypatch.setattr(candidates, "list_auto_theme_candidates", forbidden_handler)
    with _client(SimpleNamespace(id=7, is_admin=False)) as client:
        response = client.get("/admin/themes/auto-candidates")

    assert response.status_code == 403
    assert response.json() == {"detail": "admin permission required"}
    assert called is False


def test_admin_route_envelope_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_list(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"rows": [], "total": 4, "limit": kwargs["limit"], "offset": kwargs["offset"]}

    monkeypatch.setattr(candidates, "list_auto_theme_candidates", fake_list)
    with _client(SimpleNamespace(id=1, is_admin=True)) as client:
        response = client.get(
            "/admin/themes/auto-candidates",
            params={"status": "ARCHIVED", "limit": 25, "offset": 50},
        )
        invalid_limits = [
            client.get("/admin/themes/auto-candidates", params={"limit": 0}),
            client.get("/admin/themes/auto-candidates", params={"limit": 101}),
            client.get("/admin/themes/auto-candidates", params={"offset": -1}),
        ]

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "message": "ok",
        "data": {"rows": [], "total": 4, "limit": 25, "offset": 50},
    }
    assert captured == {"status": "ARCHIVED", "limit": 25, "offset": 50}
    assert [item.status_code for item in invalid_limits] == [422, 422, 422]


def test_admin_route_maps_unsupported_status_to_400(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        candidates,
        "list_auto_theme_candidates",
        lambda **_kwargs: (_ for _ in ()).throw(ValueError("unsupported AUTO candidate status: UNKNOWN")),
    )

    with _client(SimpleNamespace(id=1, is_admin=True)) as client:
        response = client.get("/admin/themes/auto-candidates", params={"status": "UNKNOWN"})

    assert response.status_code == 400
    assert response.json() == {"detail": "unsupported AUTO candidate status: UNKNOWN"}


@pytest.mark.parametrize("status", ["ACTIVE", "ARCHIVED", "REMOVED"])
def test_service_filters_global_auto_by_each_status_and_stable_id_desc(
    monkeypatch: pytest.MonkeyPatch,
    status: str,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    raw_rows = [_row(9, status=status), _row(4, status=status)]
    raw_before = copy.deepcopy(raw_rows)

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((sql, params))
        return raw_rows

    def fake_fetch_one(sql: str, params: dict[str, Any]) -> dict[str, int]:
        calls.append((sql, params))
        return {"total": 7}

    stats_calls: list[list[int]] = []
    monkeypatch.setattr(candidates, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(candidates, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(
        themes,
        "_theme_member_stats",
        lambda ids: stats_calls.append(ids) or {9: {"member_count": 2, "avg_pct_chg": 1.235}},
    )

    page = candidates.list_auto_theme_candidates(status=status.lower(), limit=2, offset=3)

    assert [row["id"] for row in page["rows"]] == [9, 4]
    assert page["rows"][0]["member_count"] == 2
    assert page["rows"][0]["avg_pct_chg"] == 1.24
    assert page["rows"][1]["member_count"] == 0
    assert page["rows"][1]["avg_pct_chg"] is None
    assert page | {"rows": []} == {"rows": [], "total": 7, "limit": 2, "offset": 3}
    assert raw_rows == raw_before
    assert stats_calls == [[9, 4]]
    assert len(calls) == 2
    page_sql, page_params = calls[0]
    total_sql, total_params = calls[1]
    for sql in (page_sql, total_sql):
        assert "kind = 'AUTO'" in sql
        assert "user_id IS NULL" in sql
        assert "status = :status" in sql
    assert "ORDER BY id DESC" in page_sql
    assert "LIMIT :limit OFFSET :offset" in page_sql
    assert "SELECT *" not in page_sql
    for column in _ROW_KEYS - {"member_count", "avg_pct_chg"}:
        assert column in page_sql
    assert "COUNT(*) AS total" in total_sql
    assert page_params == {"status": status, "limit": 2, "offset": 3}
    assert total_params == {"status": status}


def test_empty_page_is_exactly_two_queries_and_skips_stats(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_fetch_all(_sql: str, _params: dict[str, Any]) -> list[dict[str, Any]]:
        nonlocal calls
        calls += 1
        return []

    def fake_fetch_one(_sql: str, _params: dict[str, Any]) -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"total": 0}

    monkeypatch.setattr(candidates, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(candidates, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(
        themes,
        "_theme_member_stats",
        lambda _ids: pytest.fail("empty page must not query member stats"),
    )

    assert candidates.list_auto_theme_candidates() == {"rows": [], "total": 0, "limit": 50, "offset": 0}
    assert calls == 2


def test_nonempty_page_is_three_queries_with_one_batch_stats(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_fetch_all(_sql: str, _params: dict[str, Any]) -> list[dict[str, Any]]:
        nonlocal calls
        calls += 1
        return [_row(3), _row(2), _row(1)]

    def fake_fetch_one(_sql: str, _params: dict[str, Any]) -> dict[str, int]:
        nonlocal calls
        calls += 1
        return {"total": 3}

    def fake_stats(ids: list[int]) -> dict[int, dict[str, Any]]:
        nonlocal calls
        calls += 1
        assert ids == [3, 2, 1]
        return {}

    monkeypatch.setattr(candidates, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(candidates, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(themes, "_theme_member_stats", fake_stats)

    page = candidates.list_auto_theme_candidates(limit=3)
    assert len(page["rows"]) == 3
    assert calls == 3


def test_invalid_status_and_service_bounds_fail_before_queries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(candidates, "fetch_all", lambda *_args, **_kwargs: pytest.fail("query must not run"))
    monkeypatch.setattr(candidates, "fetch_one", lambda *_args, **_kwargs: pytest.fail("query must not run"))

    with pytest.raises(ValueError, match="unsupported AUTO candidate status"):
        candidates.list_auto_theme_candidates(status="UNKNOWN")
    with pytest.raises(ValueError, match="limit"):
        candidates.list_auto_theme_candidates(limit=0)
    with pytest.raises(ValueError, match="offset"):
        candidates.list_auto_theme_candidates(offset=-1)


def test_adopt_and_reject_reuse_existing_writes_and_refresh_candidate_views(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = {7: _row(7), 8: _row(8)}

    def candidate_rows(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        assert "kind = 'AUTO'" in sql and "user_id IS NULL" in sql
        rows = [
            copy.deepcopy(row)
            for row in state.values()
            if row["kind"] == "AUTO" and row["user_id"] is None and row["status"] == params["status"]
        ]
        return sorted(rows, key=lambda row: row["id"], reverse=True)[params["offset"] : params["offset"] + params["limit"]]

    def candidate_total(_sql: str, params: dict[str, Any]) -> dict[str, int]:
        return {
            "total": sum(
                row["kind"] == "AUTO" and row["user_id"] is None and row["status"] == params["status"]
                for row in state.values()
            )
        }

    def theme_fetch_one(_sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        row = state.get(params["theme_id"])
        return copy.deepcopy(row) if row else None

    def theme_returning(sql: str, params: dict[str, Any]) -> dict[str, Any] | None:
        row = state.get(params["theme_id"])
        if row is None or row["kind"] != "AUTO":
            return None
        if "SET kind = 'SYSTEM'" in sql:
            row["kind"] = "SYSTEM"
            row["status"] = "ACTIVE"
        elif "SET status = 'ARCHIVED'" in sql:
            row["status"] = "ARCHIVED"
        return copy.deepcopy(row)

    def visible_themes(_sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            copy.deepcopy(row)
            for row in state.values()
            if row["status"] == params["status"]
            and (row["kind"] == "SYSTEM" or row["user_id"] == params["user_id"])
        ]

    monkeypatch.setattr(candidates, "fetch_all", candidate_rows)
    monkeypatch.setattr(candidates, "fetch_one", candidate_total)
    monkeypatch.setattr(themes, "fetch_one", theme_fetch_one)
    monkeypatch.setattr(themes, "fetch_one_returning", theme_returning)
    monkeypatch.setattr(themes, "fetch_all", visible_themes)
    monkeypatch.setattr(themes, "_theme_member_stats", lambda _ids: {})

    assert candidates.list_auto_theme_candidates()["total"] == 2
    themes.adopt_auto_theme(7)
    assert candidates.list_auto_theme_candidates()["total"] == 1
    assert [row["id"] for row in themes.list_themes(99)] == [7]

    themes.reject_auto_theme(8)
    assert candidates.list_auto_theme_candidates()["total"] == 0
    assert candidates.list_auto_theme_candidates(status="ARCHIVED")["rows"][0]["id"] == 8


def test_plain_themes_runtime_bytes_remain_legacy_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    legacy = [{"id": 1, "slug": "system-ai", "name": "AI", "kind": "SYSTEM", "status": "ACTIVE"}]
    monkeypatch.setattr(routes.service, "list_themes", lambda *_args, **_kwargs: copy.deepcopy(legacy))

    with _client(SimpleNamespace(id=7, is_admin=True)) as client:
        response = client.get("/themes")

    assert response.status_code == 200
    assert response.content == (
        b'{"success":true,"message":"ok","data":[{"id":1,"slug":"system-ai",'
        b'"name":"AI","kind":"SYSTEM","status":"ACTIVE"}]}'
    )
    assert b"auto-candidates" not in response.content


def test_openapi_candidate_models_are_explicit_and_closed() -> None:
    app = FastAPI()
    app.include_router(routes.router)
    schema = app.openapi()
    schemas = schema["components"]["schemas"]
    row_schema = schemas["ThemeAutoCandidateRow"]
    page_schema = schemas["ThemeAutoCandidatePage"]

    assert row_schema["additionalProperties"] is False
    assert set(row_schema["properties"]) == _ROW_KEYS
    assert page_schema["additionalProperties"] is False
    assert set(page_schema["properties"]) == {"rows", "total", "limit", "offset"}
    assert page_schema["properties"]["rows"]["items"] == {"$ref": "#/components/schemas/ThemeAutoCandidateRow"}
    operation = schema["paths"]["/admin/themes/auto-candidates"]["get"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].startswith(
        "#/components/schemas/ApiEnvelope_ThemeAutoCandidatePage_"
    )
