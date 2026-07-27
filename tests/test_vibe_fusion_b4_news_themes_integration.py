from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text as sql_text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.news_service import list_news


@pytest.mark.integration
def test_b4_news_theme_filter_and_response_fields_round_trip_in_postgres():
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"postgres unavailable: {health}")

    marker = uuid4().hex
    slug = f"b4-{marker}"
    theme_id: int | None = None
    news_id: int | None = None
    try:
        with session_scope() as session:
            theme_id = session.execute(
                sql_text(
                    """
                    INSERT INTO themes (slug, name, kind, status)
                    VALUES (:slug, :name, 'SYSTEM', 'ACTIVE')
                    RETURNING id
                    """
                ),
                {"slug": slug, "name": f"B4 Theme {marker[:8]}"},
            ).scalar_one()
            news_id = session.execute(
                sql_text(
                    """
                    INSERT INTO news_articles (
                        title, title_cn, title_translated_by, summary, source, url_hash,
                        news_type, source_status, created_at, updated_at
                    )
                    VALUES (
                        :title, :title_cn, 'LLM', :summary, 'b4_test', :url_hash,
                        'global', 'ACTIVE', now(), now()
                    )
                    RETURNING id
                    """
                ),
                {
                    "title": f"B4 English title {marker}",
                    "title_cn": "B4 中文标题",
                    "summary": "B4 integration theme lane",
                    "url_hash": marker,
                },
            ).scalar_one()
            session.execute(
                sql_text(
                    """
                    INSERT INTO news_theme_tags (
                        news_id, theme_id, confidence, tagged_by, evidence, audit_id
                    )
                    VALUES (:news_id, :theme_id, 0.900, 'RULE', 'integration', 'RULE:integration')
                    """
                ),
                {"news_id": news_id, "theme_id": theme_id},
            )

        rows = list_news(theme=slug, limit=20)

        assert len(rows) == 1
        assert rows[0]["postgres_news_id"] == news_id
        assert rows[0]["title_cn"] == "B4 中文标题"
        assert rows[0]["themes"][0]["slug"] == slug
        assert rows[0]["themes"][0]["tagged_by"] == "RULE"
    finally:
        with session_scope() as session:
            if news_id is not None:
                session.execute(sql_text("DELETE FROM news_theme_tags WHERE news_id = :news_id"), {"news_id": news_id})
                session.execute(sql_text("DELETE FROM news_articles WHERE id = :news_id"), {"news_id": news_id})
            if theme_id is not None:
                session.execute(sql_text("DELETE FROM themes WHERE id = :theme_id"), {"theme_id": theme_id})
