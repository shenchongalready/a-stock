from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.ops.auth_service import _password_hash
from src.services.news.news_search_service import (
    complete_news_ingest_batch,
    refresh_news_search_vectors,
    search_news_articles,
    set_user_news_state,
    start_news_ingest_batch,
)


pytestmark = pytest.mark.slow


@pytest.fixture()
def news_search_workspace():
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")
    marker = f"news002search_{uuid.uuid4().hex[:10]}"
    with session_scope() as session:
        user1 = int(
            session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :username, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": f"{marker}_u1",
                    "email": f"{marker}_u1@example.test",
                    "password_hash": _password_hash("Test003Pass1"),
                },
            ).scalar_one()
        )
        user2 = int(
            session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :username, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": f"{marker}_u2",
                    "email": f"{marker}_u2@example.test",
                    "password_hash": _password_hash("Test003Pass1"),
                },
            ).scalar_one()
        )
        ids = []
        for idx, symbol in enumerate(["111111.SZ", "222222.SZ", "333333.SZ"], start=1):
            news_id = int(
                session.execute(
                    text(
                        """
                        INSERT INTO news_articles (
                            legacy_news_id, title, summary, content, source, published_at,
                            news_type, sentiment, impact_level, source_status, revision
                        )
                        VALUES (
                            :legacy_news_id, :title, :summary, :content, :source,
                            now() - (:offset || ' minutes')::interval,
                            'stock', 'POSITIVE', 'HIGH', 'ACTIVE', 1
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "legacy_news_id": 9100000 + idx,
                        "title": f"{marker} 搜索测试 {idx}",
                        "summary": f"{marker} 半导体 订单增长 {idx}",
                        "content": f"{marker} 正文 {symbol}",
                        "source": marker,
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
                    VALUES (:news_id, :ts_code, :name, 'mentioned', 'test', 0.9000)
                    """
                ),
                {"news_id": news_id, "ts_code": symbol, "name": f"测试股{idx}"},
            )
            ids.append(news_id)
    refresh_news_search_vectors()
    try:
        yield {"marker": marker, "user1": user1, "user2": user2, "ids": ids}
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})
            session.execute(text("DELETE FROM news_ingest_batches WHERE source = :source"), {"source": marker})
            session.execute(text("DELETE FROM app_users WHERE id IN (:u1, :u2)"), {"u1": user1, "u2": user2})


def test_news002_search_supports_cursor_and_stock_filter(news_search_workspace) -> None:
    marker = news_search_workspace["marker"]
    first_page = search_news_articles(user_id=news_search_workspace["user1"], query=marker, source=marker, limit=2)

    assert len(first_page["items"]) == 2
    assert first_page["has_more"] is True
    assert first_page["next_cursor"]
    assert all(marker in row["title"] for row in first_page["items"])

    second_page = search_news_articles(
        user_id=news_search_workspace["user1"],
        query=marker,
        source=marker,
        limit=2,
        cursor=first_page["next_cursor"],
    )
    assert len(second_page["items"]) == 1

    by_stock = search_news_articles(
        user_id=news_search_workspace["user1"],
        source=marker,
        ts_code="222222.SZ",
        limit=10,
    )
    assert len(by_stock["items"]) == 1
    assert by_stock["items"][0]["related_ts_codes"] == "222222.SZ"


def test_news002_user_state_is_isolated_per_user(news_search_workspace) -> None:
    news_id = news_search_workspace["ids"][0]
    set_user_news_state(
        user_id=news_search_workspace["user1"],
        news_id=news_id,
        read=True,
        bookmarked=True,
        hidden=True,
        note="已处理",
    )

    user1_rows = search_news_articles(
        user_id=news_search_workspace["user1"],
        source=news_search_workspace["marker"],
        include_hidden=False,
        limit=10,
    )["items"]
    user2_rows = search_news_articles(
        user_id=news_search_workspace["user2"],
        source=news_search_workspace["marker"],
        include_hidden=False,
        limit=10,
    )["items"]
    user1_with_hidden = search_news_articles(
        user_id=news_search_workspace["user1"],
        source=news_search_workspace["marker"],
        include_hidden=True,
        limit=10,
    )["items"]

    assert news_id not in {row["postgres_news_id"] for row in user1_rows}
    assert news_id in {row["postgres_news_id"] for row in user2_rows}
    hidden_row = next(row for row in user1_with_hidden if row["postgres_news_id"] == news_id)
    assert hidden_row["hidden"] is True
    assert hidden_row["bookmarked"] is True
    assert hidden_row["user_note"] == "已处理"


def test_news002_ingest_batch_records_result(news_search_workspace) -> None:
    batch = start_news_ingest_batch(
        source=news_search_workspace["marker"],
        provider="pytest",
        requested_by_user_id=news_search_workspace["user1"],
        params={"limit": 3},
    )
    completed = complete_news_ingest_batch(
        int(batch["id"]),
        status="succeeded",
        fetched_count=3,
        inserted_count=2,
        updated_count=1,
        skipped_count=0,
        metadata={"ok": True},
    )

    assert completed is not None
    assert completed["status"] == "succeeded"
    assert completed["fetched_count"] == 3
    assert completed["inserted_count"] == 2
    assert completed["updated_count"] == 1
