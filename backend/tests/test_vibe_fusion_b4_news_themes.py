from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.api.news_event_routes as news_event_routes
from src.api.auth_dependencies import current_user
from src.api.router import router
from src.infrastructure import schema
from src.services.ops.auth_service import CurrentUser
from src.services.ops import theme_service
from src.services.news import news_theme_service
from src.services.data_sync.task_handlers import known_task_types


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "alembic/versions/20260616_042_vibe_fusion_news_theme_tags.py"


def test_b4_migration_and_schema_are_incremental():
    migration = MIGRATION.read_text()
    core_sql = schema.CORE_SCHEMA_SQL

    assert 'revision = "20260616_042"' in migration
    assert 'down_revision = "20260615_041"' in migration
    assert "ALTER TABLE IF EXISTS news_events ADD COLUMN IF NOT EXISTS title_cn VARCHAR" in migration
    assert "ALTER TABLE IF EXISTS news_events ADD COLUMN IF NOT EXISTS title_translated_by VARCHAR" in migration
    assert "CREATE TABLE IF NOT EXISTS news_theme_tags" in migration
    assert "UNIQUE(news_id, theme_id)" in migration
    assert "CREATE INDEX IF NOT EXISTS idx_news_theme_tags_theme" in migration
    assert "DROP COLUMN IF EXISTS" in migration

    # DM-4 P2 (migration 20260622_070) dropped the superseded news_events table,
    # so its B4 title_cn / title_translated_by columns left the snapshot. The
    # historical increment is still recorded by migration 042 asserted above;
    # news_theme_tags remains the live B4 snapshot artifact.
    assert "CREATE TABLE IF NOT EXISTS news_events" not in core_sql
    assert "CREATE TABLE IF NOT EXISTS news_theme_tags" in core_sql
    assert "news_theme_tags" in schema.CORE_TABLES


def test_b4_news_route_adds_theme_param_without_replacing_old_route_contract():
    methods_by_path: dict[str, set[str]] = {}
    for route in router.routes:
        path = getattr(route, "path", "")
        if path.startswith("/news"):
            methods_by_path.setdefault(path, set()).update(route.methods)

    assert methods_by_path["/news"] >= {"GET"}
    assert methods_by_path["/news/theme-tags/backfill/async"] >= {"POST"}
    assert all(
        not inspect.iscoroutinefunction(route.endpoint)
        for route in router.routes
        if getattr(route, "path", "") in {"/news", "/news/theme-tags/backfill/async"}
    )

    route_source = Path("src/api/news_event_routes.py").read_text()
    assert "theme: str | None = Query(default=None" in route_source
    assert "theme=theme" in route_source
    assert "list_news(" in route_source


def test_b4_theme_service_enriches_news_rows_with_title_cn_and_themes(monkeypatch):
    def fake_fetch_all(sql: str, params: dict | None = None):
        assert "news_theme_tags" in sql
        assert params == {"news_ids": [11]}
        return [
            {
                "news_id": 11,
                "title_cn": "英伟达发布新芯片",
                "title_translated_by": "LLM",
                "theme_id": 3,
                "slug": "ai-chip",
                "name": "AI 芯片",
                "name_en": "AI Chip",
                "category": "算力",
                "confidence": 0.9,
                "tagged_by": "RULE",
                "evidence": "keyword matched: AI 芯片",
                "audit_id": "RULE:x",
            }
        ]

    monkeypatch.setattr(news_theme_service, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(news_theme_service, "_table_exists", lambda table: True)

    rows = news_theme_service.enrich_news_theme_fields([{"postgres_news_id": 11, "title": "Nvidia launches chip"}])

    assert rows[0]["title_cn"] == "英伟达发布新芯片"
    assert rows[0]["title_translated_by"] == "LLM"
    assert rows[0]["themes"] == [
        {
            "id": 3,
            "slug": "ai-chip",
            "name": "AI 芯片",
            "name_en": "AI Chip",
            "category": "算力",
            "confidence": 0.9,
            "tagged_by": "RULE",
            "evidence": "keyword matched: AI 芯片",
            "audit_id": "RULE:x",
        }
    ]


def test_b4_rule_tagging_prefers_theme_keywords_and_members():
    tags = news_theme_service._rule_tags_for_news(
        {
            "title": "AI 芯片需求继续增长",
            "summary": "600000.SH 进入观察范围",
            "related_ts_codes": "600000.SH",
        },
        [{"id": 3, "slug": "ai-chip", "name": "AI 芯片", "name_en": "AI Chip", "category": "算力"}],
        {"600000.SH": [{"theme_id": 4, "slug": "bank", "name": "银行"}]},
    )

    by_theme = {tag["theme_id"]: tag for tag in tags}
    assert by_theme[3]["tagged_by"] == "RULE"
    assert "keyword matched" in by_theme[3]["evidence"]
    assert by_theme[4]["confidence"] == news_theme_service.MEMBER_CONFIDENCE


def test_ti1_news_theme_tagging_uses_only_system_themes(monkeypatch):
    captured_sql: list[str] = []

    def fake_fetch_all(sql: str, params: dict | None = None):
        captured_sql.append(sql)
        if "FROM themes" in sql and "theme_members" not in sql:
            assert "kind = 'SYSTEM'" in sql
            return [{"id": 1, "slug": "system-ai", "name": "AI", "name_en": None, "category": "SYSTEM"}]
        if "FROM theme_members" in sql:
            assert "t.kind = 'SYSTEM'" in sql
            return [{"theme_id": 1, "ts_code": "600000.SH", "slug": "system-ai", "name": "AI"}]
        raise AssertionError(f"unexpected SQL: {sql}")

    monkeypatch.setattr(news_theme_service, "fetch_all", fake_fetch_all)

    themes = news_theme_service._active_themes()
    members = news_theme_service._theme_members_by_code()
    tags = news_theme_service._rule_tags_for_news(
        {"title": "AI 行业新闻", "related_ts_codes": "600000.SH"},
        themes,
        members,
    )

    assert themes == [{"id": 1, "slug": "system-ai", "name": "AI", "name_en": None, "category": "SYSTEM"}]
    assert set(members) == {"600000.SH"}
    assert {tag["theme_id"] for tag in tags} == {1}
    assert len(captured_sql) == 2


def test_b4_nw1_news_theme_enrichment_is_best_effort_when_tag_table_unavailable(monkeypatch):
    monkeypatch.setattr(news_theme_service, "_table_exists", lambda table: False)

    rows = news_theme_service.enrich_news_theme_fields([{"postgres_news_id": 11, "title": "plain news"}])

    assert rows == [{"postgres_news_id": 11, "title": "plain news", "title_cn": None, "title_translated_by": None, "themes": []}]


def test_b4_task_registration_and_llm_timeout_are_explicit():
    service_source = inspect.getsource(news_theme_service)

    assert "news.theme_tagging" in known_task_types()
    assert "LLMClient(" in service_source
    assert 'timeout=int(runtime_profile["timeout_seconds"])' in service_source
    assert "config_service.record_external_call_audit" in service_source


def test_p3_news_theme_backfill_is_admin_only(monkeypatch):
    app = FastAPI()
    app.include_router(news_event_routes.router)
    client = TestClient(app)

    def user(role: str) -> CurrentUser:
        return CurrentUser(
            id=7,
            username=f"{role.lower()}-user",
            display_name=None,
            email=None,
            role=role,
            status="ACTIVE",
        )

    app.dependency_overrides[current_user] = lambda: user("USER")
    response = client.post("/news/theme-tags/backfill/async", json={"limit": 1})
    assert response.status_code == 403

    captured: dict[str, object] = {}

    monkeypatch.setattr(news_event_routes.config_service, "assert_llm_profile_usable", lambda *_args, **_kwargs: None)

    def fake_enqueue_news_theme_tagging(**kwargs):
        captured.update(kwargs)
        return {"task_id": 123}

    monkeypatch.setattr(news_event_routes, "enqueue_news_theme_tagging", fake_enqueue_news_theme_tagging)

    app.dependency_overrides[current_user] = lambda: user("ADMIN")
    response = client.post("/news/theme-tags/backfill/async", json={"limit": 1, "llm_profile_id": 9})

    assert response.status_code == 200
    assert response.json()["data"] == {"task_id": 123}
    assert captured["user_id"] == 7
    assert captured["limit"] == 1
    assert captured["llm_profile_id"] == 9

    app.dependency_overrides.clear()


def test_b5_cw2_theme_slug_collision_maps_to_value_error(monkeypatch):
    monkeypatch.setattr(theme_service, "fetch_one", lambda *args, **kwargs: {"id": 9})

    with pytest.raises(ValueError, match="theme slug already exists"):
        theme_service.create_theme(1, {"slug": "duplicate", "name": "Duplicate"})
