from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import pytest

from src.api.router import router
from src.infrastructure import schema, sql_identifiers
from src.services.ops import theme_service, watchlist_service


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "alembic/versions/20260615_041_vibe_fusion_themes_watchlist_groups.py"


def test_b5_migration_schema_and_dynamic_set_whitelist_are_registered():
    migration = MIGRATION.read_text()

    assert 'revision = "20260615_041"' in migration
    assert 'down_revision = "20260615_040"' in migration
    assert "CREATE TABLE IF NOT EXISTS themes" in migration
    assert "CREATE TABLE IF NOT EXISTS theme_members" in migration
    assert "CREATE TABLE IF NOT EXISTS watchlist_groups" in migration
    assert "ALTER TABLE watchlist ADD COLUMN IF NOT EXISTS group_id BIGINT" in migration
    assert "UNIQUE(portfolio_id, ts_code)" not in migration
    assert "CREATE UNIQUE INDEX" not in migration

    core_sql = schema.CORE_SCHEMA_SQL
    assert "group_id BIGINT" in core_sql
    assert "CREATE TABLE IF NOT EXISTS themes" in core_sql
    assert "CREATE TABLE IF NOT EXISTS theme_members" in core_sql
    assert "CREATE TABLE IF NOT EXISTS watchlist_groups" in core_sql
    assert {"themes", "theme_members", "watchlist_groups"}.issubset(set(schema.CORE_TABLES))

    assert sql_identifiers.ALLOWED_TABLE_COLUMNS["themes"] >= {
        "name",
        "name_en",
        "category",
        "parent_id",
        "description",
        "sort_order",
        "status",
        "updated_at",
    }
    assert sql_identifiers.ALLOWED_TABLE_COLUMNS["watchlist_groups"] >= {
        "name",
        "kind",
        "theme_id",
        "sort_order",
        "status",
        "updated_at",
    }


def test_b5_routes_are_registered_as_sync_endpoints():
    methods_by_path: dict[str, set[str]] = {}
    for route in router.routes:
        path = getattr(route, "path", "")
        if path.startswith(("/themes", "/watchlist-groups", "/watchlist")):
            methods_by_path.setdefault(path, set()).update(route.methods)

    assert methods_by_path["/themes"] >= {"GET", "POST"}
    assert methods_by_path["/themes/{theme_id}"] >= {"GET", "PATCH", "DELETE"}
    assert methods_by_path["/themes/{theme_id}/members"] >= {"GET", "POST"}
    assert methods_by_path["/themes/{theme_id}/members/{ts_code}"] >= {"DELETE"}
    assert methods_by_path["/watchlist-groups"] >= {"GET", "POST"}
    assert methods_by_path["/watchlist-groups/{group_id}"] >= {"GET", "PATCH", "DELETE"}
    assert methods_by_path["/watchlist"] >= {"GET", "POST"}

    endpoints = [
        route.endpoint
        for route in router.routes
        if getattr(route, "path", "").startswith(("/themes", "/watchlist-groups"))
    ]
    assert endpoints
    assert all(not inspect.iscoroutinefunction(endpoint) for endpoint in endpoints)


def test_theme_service_uses_helper_queries_and_whitelisted_patch_columns():
    source = inspect.getsource(theme_service)

    assert "session_scope" not in source
    assert "fetch_all(" in source
    assert "fetch_one(" in source
    assert "fetch_one_returning(" in source
    assert 'require_column("themes"' in source
    assert 'require_column("watchlist_groups"' in source
    assert "SYSTEM themes are read-only" in source


def test_theme_update_rejects_self_parent_and_parent_cycle(monkeypatch):
    rows = {
        1: {"id": 1, "user_id": 1, "kind": "USER", "status": "ACTIVE", "parent_id": 2},
        2: {"id": 2, "user_id": 1, "kind": "USER", "status": "ACTIVE", "parent_id": 1},
    }

    monkeypatch.setattr(theme_service, "fetch_one", lambda _sql, params=None: rows.get(int((params or {})["theme_id"])))
    monkeypatch.setattr(theme_service, "fetch_one_returning", lambda _sql, params=None: {"id": params["theme_id"], **(params or {})})

    with pytest.raises(ValueError, match="parent_id cannot point to self"):
        theme_service.update_theme(1, 1, {"parent_id": 1})

    with pytest.raises(ValueError, match="parent_id would create a cycle"):
        theme_service.update_theme(1, 1, {"parent_id": 2})


def test_theme_update_allows_normal_parent(monkeypatch):
    rows = {
        1: {"id": 1, "user_id": 1, "kind": "USER", "status": "ACTIVE", "parent_id": None},
        2: {"id": 2, "user_id": 1, "kind": "USER", "status": "ACTIVE", "parent_id": None},
    }
    captured: dict[str, Any] = {}

    monkeypatch.setattr(theme_service, "fetch_one", lambda _sql, params=None: rows.get(int((params or {})["theme_id"])))

    def fake_fetch_one_returning(_sql: str, params: dict[str, Any] | None = None):
        captured.update(params or {})
        return {"id": params["theme_id"], "parent_id": params["parent_id"]}

    monkeypatch.setattr(theme_service, "fetch_one_returning", fake_fetch_one_returning)

    row = theme_service.update_theme(1, 1, {"parent_id": 2})

    assert row["parent_id"] == 2
    assert captured["parent_id"] == 2


def test_watchlist_upsert_omits_group_update_when_group_id_is_not_supplied(monkeypatch):
    executed: list[tuple[str, dict[str, Any]]] = []
    existing = {"id": 77, "ts_code": "600000.SH", "group_id": 9}

    def fake_fetch_one(sql: str, params: dict[str, Any] | None = None):
        return existing

    def fake_execute(sql: str, params: dict[str, Any] | None = None):
        executed.append((sql, params or {}))
        return 1

    monkeypatch.setattr(watchlist_service, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(watchlist_service, "execute", fake_execute)
    monkeypatch.setattr(watchlist_service, "get_stock_name", lambda ts_code: "浦发银行")

    row = watchlist_service.upsert_watchlist_item(
        ts_code="600000.SH",
        user_id=1,
        account_id=None,
        family_id=1,
        source="MANUAL",
    )

    assert row == existing
    assert executed
    update_sql, update_params = executed[0]
    assert "group_id = :group_id" not in update_sql
    assert "group_id" not in update_params


def test_watchlist_upsert_validates_and_sets_group_when_group_id_is_supplied(monkeypatch):
    executed: list[tuple[str, dict[str, Any]]] = []
    validated: list[dict[str, Any]] = []
    existing = {"id": 78, "ts_code": "600000.SH", "group_id": 3}

    def fake_execute(sql: str, params: dict[str, Any] | None = None):
        executed.append((sql, params or {}))
        return 1

    monkeypatch.setattr(watchlist_service, "fetch_one", lambda sql, params=None: existing)
    monkeypatch.setattr(watchlist_service, "execute", fake_execute)
    monkeypatch.setattr(watchlist_service, "get_stock_name", lambda ts_code: "浦发银行")
    monkeypatch.setattr(
        watchlist_service,
        "_assert_watchlist_group_for_user",
        lambda **kwargs: validated.append(kwargs),
    )

    watchlist_service.upsert_watchlist_item(
        ts_code="600000.SH",
        user_id=1,
        account_id=None,
        family_id=1,
        group_id=3,
        source="MANUAL",
    )

    assert validated == [{"user_id": 1, "account_id": None, "group_id": 3}]
    update_sql, update_params = executed[0]
    assert "group_id = :group_id" in update_sql
    assert update_params["group_id"] == 3
