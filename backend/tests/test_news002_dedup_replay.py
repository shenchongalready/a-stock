from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.ops.auth_service import _password_hash
from src.services.news.news_dedup_service import (
    link_batch_article,
    list_dedup_clusters,
    rebuild_dedup_clusters,
    register_news_object_ref,
    replay_news_ingest_batch,
)
from src.services.news.news_search_service import (
    complete_news_ingest_batch,
    refresh_news_search_vectors,
    search_news_articles,
    start_news_ingest_batch,
)


pytestmark = pytest.mark.slow


@pytest.fixture()
def dedup_workspace():
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")
    marker = f"news002dedup_{uuid.uuid4().hex[:10]}"
    with session_scope() as session:
        stale_ids = [
            int(row[0])
            for row in session.execute(
                text("SELECT id FROM news_articles WHERE legacy_news_id IN (9200001, 9200002)")
            ).all()
        ]
        if stale_ids:
            session.execute(text("DELETE FROM news_object_refs WHERE news_id = ANY(:ids)"), {"ids": stale_ids})
            session.execute(text("DELETE FROM news_ingest_batch_articles WHERE news_id = ANY(:ids)"), {"ids": stale_ids})
            session.execute(text("DELETE FROM news_dedup_cluster_members WHERE news_id = ANY(:ids)"), {"ids": stale_ids})
            session.execute(text("DELETE FROM news_stock_links WHERE news_id = ANY(:ids)"), {"ids": stale_ids})
            session.execute(text("DELETE FROM news_industry_links WHERE news_id = ANY(:ids)"), {"ids": stale_ids})
            session.execute(text("DELETE FROM news_source_links WHERE news_id = ANY(:ids)"), {"ids": stale_ids})
            session.execute(text("DELETE FROM news_article_versions WHERE news_id = ANY(:ids)"), {"ids": stale_ids})
            session.execute(text("DELETE FROM news_articles WHERE id = ANY(:ids)"), {"ids": stale_ids})
        user_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :username, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": marker,
                    "email": f"{marker}@example.test",
                    "password_hash": _password_hash("Test003Pass1"),
                },
            ).scalar_one()
        )
        ids = []
        for idx, source in enumerate([f"{marker}_a", f"{marker}_b"], start=1):
            news_id = int(
                session.execute(
                    text(
                        """
                        INSERT INTO news_articles (
                            legacy_news_id, title, summary, content, source, published_at,
                            news_type, source_status, content_hash, revision
                        )
                        VALUES (
                            :legacy_news_id, :title, :summary, :content, :source,
                            now() - (:offset || ' minutes')::interval,
                            'stock', 'ACTIVE', :content_hash, 1
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "legacy_news_id": 9200000 + idx,
                        "title": f"{marker} 同一事件多来源报道",
                        "summary": f"{marker} 重复摘要",
                        "content": f"{marker} 重复正文",
                        "source": source,
                        "content_hash": f"{marker}_same_hash",
                        "offset": idx,
                    },
                ).scalar_one()
            )
            session.execute(
                text(
                    """
                    INSERT INTO news_stock_links (
                        news_id, ts_code, stock_name, relation_type, match_method, confidence
                    )
                    VALUES (:news_id, '000001.SZ', '平安银行', 'mentioned', 'test', 0.9000)
                    """
                ),
                {"news_id": news_id},
            )
            ids.append(news_id)
    refresh_news_search_vectors()
    try:
        yield {"marker": marker, "user_id": user_id, "ids": ids}
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM news_articles WHERE source LIKE :source"), {"source": f"{marker}%"})
            session.execute(text("DELETE FROM news_ingest_batches WHERE source = :source"), {"source": marker})
            session.execute(text("DELETE FROM app_users WHERE id = :user_id"), {"user_id": user_id})


def test_news002_rebuilds_dedup_clusters_for_duplicate_content(dedup_workspace) -> None:
    result = rebuild_dedup_clusters(source=f"{dedup_workspace['marker']}_a", limit=10)
    assert result["clusters_touched"] == 0

    result = rebuild_dedup_clusters()
    with session_scope() as session:
        matching = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT c.*, COUNT(m.id) AS member_count
                    FROM news_dedup_clusters c
                    JOIN news_dedup_cluster_members m ON m.cluster_id = c.id
                    WHERE c.content_hash = :content_hash
                    GROUP BY c.id
                    """
                ),
                {"content_hash": f"{dedup_workspace['marker']}_same_hash"},
            ).mappings().all()
        ]

    assert result["clusters_touched"] >= 1
    assert matching
    assert int(matching[0]["member_count"]) == 2


def test_news002_search_returns_ranking_explanation(dedup_workspace) -> None:
    rows = search_news_articles(
        user_id=dedup_workspace["user_id"],
        query=dedup_workspace["marker"],
        ts_code="000001.SZ",
        limit=5,
    )["items"]

    assert rows
    explanation = rows[0]["ranking_explanation"]
    assert "formula" in explanation
    assert explanation["stock_link_confidence"] > 0
    assert rows[0]["ranking_score"] >= rows[0]["search_score"]


def test_news002_batch_replay_plan_execution_and_object_refs(dedup_workspace, monkeypatch) -> None:
    batch = start_news_ingest_batch(
        source="sina_roll",
        provider="pytest",
        requested_by_user_id=dedup_workspace["user_id"],
        params={"mode": "dedup", "sources": ["sina_roll"], "limit_per_source": 3},
    )
    link_batch_article(
        batch_id=int(batch["id"]),
        news_id=dedup_workspace["ids"][0],
        legacy_news_id=9200001,
        action="inserted",
        source=dedup_workspace["marker"],
        metadata={"ok": True},
    )
    complete_news_ingest_batch(int(batch["id"]), status="succeeded", fetched_count=1, inserted_count=1)
    plan = replay_news_ingest_batch(int(batch["id"]))
    calls: list[dict] = []

    def fake_sync_news(**kwargs):
        calls.append(kwargs)
        return {"batch_id": 98765, "fetched": 0, "inserted": 0, "saved": 0, "results": []}

    monkeypatch.setattr("src.services.news_service.sync_news", fake_sync_news)
    executed = replay_news_ingest_batch(
        int(batch["id"]),
        dry_run=False,
        requested_by_user_id=dedup_workspace["user_id"],
        limit_per_source=2,
    )
    obj = register_news_object_ref(
        news_id=dedup_workspace["ids"][0],
        object_type="raw_json",
        object_path="data/raw/news/example.json",
        storage_backend="local",
        content_hash="hash-example",
        byte_size=12,
        metadata={"test": True},
    )

    assert plan["dry_run"] is True
    assert plan["replay_supported"] is True
    assert plan["execution_supported"] is True
    assert plan["effective_params"]["sources"] == ["sina_roll"]
    assert executed["executed"] is True
    assert executed["replay_batch_id"] == 98765
    assert calls[0]["sources"] == ["sina_roll"]
    assert calls[0]["limit_per_source"] == 2
    assert plan["article_actions"][0]["action"] == "inserted"
    assert obj["object_type"] == "raw_json"
    assert obj["object_path"] == "data/raw/news/example.json"
