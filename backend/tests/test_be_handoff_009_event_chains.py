from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text as sql_text

from src.api.news_event_routes import router as news_event_router
from src.api.router import router
from src.infrastructure.postgres import postgres_health, session_scope
from src.infrastructure import schema
from src.services.event.event_narrative_service import (
    _impact_table_name,
    run_event_narrative_grouping,
)
from src.services.data_sync.task_handlers import known_task_types


def test_be_handoff_009_migration_schema_route_and_task_contracts():
    migration = Path("alembic/versions/20260616_045_event_narratives.py").read_text(encoding="utf-8")
    core_sql = schema.CORE_SCHEMA_SQL
    routes = {
        route.path: route.methods
        for route in router.routes
        if getattr(route, "path", "").startswith("/events")
    }
    route_source = Path("src/api/news_event_routes.py").read_text(encoding="utf-8")

    assert 'revision = "20260616_045"' in migration
    assert 'down_revision = "20260616_044"' in migration
    assert "CREATE SEQUENCE IF NOT EXISTS event_narratives_id_seq" in migration
    assert "event_narratives" in schema.CORE_TABLES
    assert "CREATE TABLE IF NOT EXISTS event_narratives" in core_sql

    # DM-3 Phase 2: GET /events pruned (Part A 删候选, zero callers); impacts/chains stay live.
    assert "/events" not in routes
    assert routes["/events/impacts"] == {"GET"}
    assert routes["/events/chains"] == {"GET"}
    assert "_format_event_impact_row(row) for row in list_event_impacts_pg" in route_source
    assert "event_a_share_impacts" not in route_source
    assert "events.narrative_grouping" in known_task_types()


@pytest.mark.integration
def test_be_handoff_009_event_chain_round_trip_with_structured_path_and_citations():
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"postgres unavailable: {health}")

    marker = uuid4().hex
    event_id = f"be009-{marker}"
    ts_code = "689999.SH"
    topic = f"BE009-{marker[:8]}"
    mapping_id = f"be009-map-{marker}"
    news_id: int | None = None
    impact_table = _impact_table_name()
    # narrative wire 车(2026-07-11)族修:run_event_narrative_grouping(limit=50) 会对近窗全部
    # event_records 分组——真实事件也会被写成 narratives。原 teardown 只删含 fixture event 的组,
    # 留下真实事件组 = 台账 17 行残留根因。修法 = before 快照 id 集,teardown 删本 run 新增的全部
    # narrative(id 不在快照内);upsert 撞既有 slug 只更新不新增,该行不删(best-effort·注明)。
    # ★前提=disposable DB / B1 总闸(integration 测经 TEST_DATABASE_URL 跑):差集删法对「生产库」
    # 不安全——若与 22:15 events_narrative_grouping cron 并发,cron 写的合法 narrative 会落进
    # 差集被误删。禁止对生产库跑本测试(三眼回炉④注·2026-07-11)。
    before_narrative_ids: list[int] | None = None
    app = FastAPI()
    app.include_router(news_event_router)
    client = TestClient(app)

    try:
        with session_scope() as session:
            before_narrative_ids = [
                int(row[0]) for row in session.execute(sql_text("SELECT id FROM event_narratives")).all()
            ]
            news_id = session.execute(
                sql_text(
                    """
                    INSERT INTO news_articles (
                        title, summary, content, source, url, url_hash,
                        published_at, news_type, created_at, updated_at
                    )
                    VALUES (
                        :title, :summary, :content, :source, :url, :url_hash,
                        now(), 'global', now(), now()
                    )
                    RETURNING id
                    """
                ),
                {
                    "title": f"BE009 source {marker}",
                    "summary": "BE009 narrative source summary",
                    "content": "BE009 narrative source content",
                    "source": "be009_news",
                    "url": f"https://example.test/be009/{marker}",
                    "url_hash": marker,
                },
            ).scalar_one()
            session.execute(
                sql_text(
                    """
                    INSERT INTO event_records (
                        event_id, event_title, event_summary, event_type, event_level,
                        event_time, event_confidence, final_confidence, affected_topics,
                        affected_industries, confidence_breakdown, metadata,
                        created_at, updated_at
                    )
                    VALUES (
                        :event_id, :event_title, :event_summary, :event_type, 'HIGH',
                        now(), 0.820, 0.860, CAST(:affected_topics AS jsonb),
                        CAST('[]' AS jsonb), CAST('{}' AS jsonb), CAST('{}' AS jsonb),
                        now(), now()
                    )
                    """
                ),
                {
                    "event_id": event_id,
                    "event_title": f"BE009 订单催化 {marker}",
                    "event_summary": "订单带来产业链催化",
                    "event_type": "supply_chain",
                    "affected_topics": f'["{topic}"]',
                },
            )
            session.execute(
                sql_text(
                    """
                    INSERT INTO event_source_links (
                        event_id, news_id, legacy_news_id, source_role,
                        similarity_score, source, source_type, metadata, created_at
                    )
                    VALUES (
                        :event_id, :news_id, :legacy_news_id, 'primary',
                        0.910, 'be009_news', 'news', CAST('{}' AS jsonb), now()
                    )
                    """
                ),
                {"event_id": event_id, "news_id": news_id, "legacy_news_id": news_id},
            )
            session.execute(
                sql_text(
                    """
                    INSERT INTO a_share_mappings (
                        id, topic, industry_chain_node, ts_code, stock_name,
                        relation_type, relation_strength, evidence, evidence_source, updated_at
                    )
                    VALUES (
                        :id, :topic, '机场算力配套', :ts_code, 'BE009股份',
                        'beneficiary', 0.880, '结构化映射证据', 'rule_fixture', now()
                    )
                    """
                ),
                {"id": mapping_id, "topic": topic, "ts_code": ts_code},
            )
            if impact_table == "event_stock_impacts":
                impact_sql = f"""
                    INSERT INTO {impact_table} (
                        event_id, ts_code, stock_name, impact_direction, impact_level,
                        impact_path, mapping_confidence, final_confidence,
                        market_validation, reasoning, risks, metadata,
                        created_at, updated_at
                    )
                    VALUES (
                        :event_id, :ts_code, 'BE009股份', 'positive', 'HIGH',
                        'text impact path should not be returned', 0.880, 0.840,
                        CAST('{{}}' AS jsonb), 'fixture reasoning', 'fixture risk',
                        CAST('{{}}' AS jsonb), now(), now()
                    )
                    """
            else:
                impact_sql = f"""
                    INSERT INTO {impact_table} (
                        event_id, ts_code, stock_name, impact_direction, impact_level,
                        impact_path, mapping_confidence, final_confidence,
                        market_validation, reasoning, risks, created_at
                    )
                    VALUES (
                        :event_id, :ts_code, 'BE009股份', 'positive', 'HIGH',
                        'text impact path should not be returned', 0.880, 0.840,
                        CAST('{{}}' AS json), 'fixture reasoning', 'fixture risk', now()
                    )
                    """
            session.execute(sql_text(impact_sql), {"event_id": event_id, "ts_code": ts_code})

        grouping = run_event_narrative_grouping(limit=50, window_days=7)
        assert grouping["groups_written"] >= 1

        response = client.get("/events/chains", params={"limit": 1, "offset": 0, "ts_code": ts_code, "theme": topic})
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["total"] >= 1
        assert data["limit"] == 1
        assert data["offset"] == 0
        assert len(data["rows"]) == 1

        row = data["rows"][0]
        narrative = row["narrative"]
        catalyst = row["catalysts"][0]
        target = catalyst["targets"][0]
        path = target["path"]

        assert 0 <= narrative["confidence"] <= 1
        assert 0 <= catalyst["confidence"] <= 1
        assert 0 <= target["confidence"] <= 1
        assert narrative["impact_level"] == "HIGH"
        assert catalyst["impact_level"] == "HIGH"
        assert target["impact_level"] == "HIGH"
        assert path == {
            "topic": topic,
            "industry_chain_node": "机场算力配套",
            "relation_type": "beneficiary",
            "relation_strength": 0.88,
            "evidence": "结构化映射证据",
            "evidence_source": "rule_fixture",
        }
        assert "->" not in str(path)
        for citation_list in (narrative["citations"], catalyst["citations"], target["citations"]):
            assert citation_list
            assert citation_list[0]["title"] == f"BE009 source {marker}"
            assert citation_list[0]["source"] == "be009_news"
            assert citation_list[0]["url"] == f"https://example.test/be009/{marker}"
            assert citation_list[0]["audit_id"] == "event_narrative_rules_v1"

        page_2 = client.get("/events/chains", params={"limit": 1, "offset": data["total"], "ts_code": ts_code})
        assert page_2.status_code == 200
        assert page_2.json()["data"]["rows"] == []
    finally:
        with session_scope() as session:
            if before_narrative_ids is not None:
                # 族修:删本 run 产的全部 narrative(非只 fixture 组);快照没拿到(None)则本 run 未跑到
                # grouping,无新增可清
                session.execute(
                    sql_text("DELETE FROM event_narratives WHERE NOT (id = ANY(:before_ids))"),
                    {"before_ids": before_narrative_ids},
                )
            session.execute(sql_text(f"DELETE FROM {impact_table} WHERE event_id = :event_id"), {"event_id": event_id})
            session.execute(sql_text("DELETE FROM a_share_mappings WHERE id = :id"), {"id": mapping_id})
            session.execute(sql_text("DELETE FROM event_source_links WHERE event_id = :event_id"), {"event_id": event_id})
            session.execute(sql_text("DELETE FROM event_records WHERE event_id = :event_id"), {"event_id": event_id})
            if news_id is not None:
                session.execute(sql_text("DELETE FROM news_articles WHERE id = :news_id"), {"news_id": news_id})
