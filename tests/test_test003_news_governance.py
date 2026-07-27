from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

import pytest

from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.news_service import (
    NewsItem,
    list_holding_related_news,
    list_news,
    mark_news_source_unavailable,
    purge_old_news,
    retract_news_item,
    save_news_item,
)
from src.services.ops.auth_service import _password_hash


pytestmark = pytest.mark.slow


@dataclass(frozen=True)
class NewsWorkspace:
    marker: str
    source: str
    user_id: int
    account_id: int
    ts_code: str


@pytest.fixture()
def news_workspace() -> Iterator[NewsWorkspace]:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")
    marker = f"test003_news_{uuid.uuid4().hex[:10]}"
    source = marker
    ts_code = "000001.SZ"
    with session_scope() as session:
        user_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :display_name, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": marker,
                    "display_name": marker,
                    "email": f"{marker}@example.test",
                    "password_hash": _password_hash("Test003Pass1"),
                },
            ).scalar_one()
        )
        account_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO investment_accounts (
                        user_id, broker_name, account_name, account_no_masked, account_type, currency, status, metadata
                    )
                    VALUES (:user_id, 'TEST', :name, '***004', 'SECURITIES', 'CNY', 'ACTIVE', '{"source":"test003"}'::jsonb)
                    RETURNING id
                    """
                ),
                {"user_id": user_id, "name": marker},
            ).scalar_one()
        )
    try:
        yield NewsWorkspace(marker=marker, source=source, user_id=user_id, account_id=account_id, ts_code=ts_code)
    finally:
        with session_scope() as session:
            # B1-③ 中止安全:反查(links JOIN news)在测试正文 purge 新闻后即空→事件泄漏;
            # UNION 直删句柄=事件标题 marker 前缀(测试新闻标题恒以 marker 开头·抽取事件承接),
            # 新闻先没了也全回收
            event_ids = [
                str(row[0])
                for row in session.execute(
                    text(
                        """
                        SELECT DISTINCT l.event_id
                        FROM event_source_links l
                        JOIN news_articles a ON a.id = l.news_id
                        WHERE a.source = :source
                        UNION
                        SELECT event_id FROM event_records WHERE event_title LIKE :marker_pat
                        """
                    ),
                    {"source": source, "marker_pat": f"{marker}%"},
                ).all()
                if row[0]
            ]
            if event_ids:
                session.execute(text("DELETE FROM ts_event_returns WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})  # B1-③ 补全
                session.execute(text("DELETE FROM event_stock_impacts WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_entities WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_source_links WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
            session.execute(text("DELETE FROM event_records WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": source})
            session.execute(text("DELETE FROM object_assets WHERE metadata->>'source' = :source"), {"source": source})
            session.execute(text("DELETE FROM reports WHERE report_type = :source"), {"source": source})
            session.execute(text("DELETE FROM investment_accounts WHERE user_id = :user_id"), {"user_id": user_id})
            session.execute(text("DELETE FROM auth_audit_logs WHERE actor_user_id = :user_id OR target_user_id = :user_id"), {"user_id": user_id})
            session.execute(text("DELETE FROM auth_sessions WHERE user_id = :user_id"), {"user_id": user_id})
            session.execute(text("DELETE FROM auth_api_tokens WHERE user_id = :user_id"), {"user_id": user_id})
            session.execute(text("DELETE FROM password_reset_codes WHERE user_id = :user_id"), {"user_id": user_id})
            session.execute(text("DELETE FROM app_users WHERE id = :user_id"), {"user_id": user_id})


def _item(workspace: NewsWorkspace, *, title: str, url: str, content: str, days_ago: int = 0) -> NewsItem:
    return NewsItem(
        title=title,
        summary=content[:120],
        content=content,
        source=workspace.source,
        url=url,
        published_at=datetime.now() - timedelta(days=days_ago),
        related_ts_codes=workspace.ts_code,
        sentiment="POSITIVE",
        impact_level="HIGH",
        news_type="stock",
        source_type="test",
        language="zh",
        country="CN",
        source_confidence=0.7,
    )


def _event_ids_for_news(news_id: int) -> list[str]:
    with session_scope() as session:
        rows = session.execute(
            text(
                """
                SELECT event_id
                FROM event_source_links
                WHERE news_id = :news_id OR legacy_news_id = :news_id
                """
            ),
            {"news_id": news_id},
        ).all()
    pg_ids = [str(row[0]) for row in rows if row[0]]
    if pg_ids:
        return pg_ids
    return []


def test_news_revision_keeps_id_and_reextracts_events(news_workspace: NewsWorkspace) -> None:
    url = f"https://example.test/{news_workspace.marker}/revision"
    first = save_news_item(
        _item(news_workspace, title=f"{news_workspace.marker} 一期订单增长", url=url, content="一期订单增长 利好 000001.SZ"),
        dedup_similarity=False,
    )
    news_id = int(first["news"]["id"])
    first_events = _event_ids_for_news(news_id)

    second = save_news_item(
        _item(news_workspace, title=f"{news_workspace.marker} 二期订单重大增长", url=url, content="二期订单重大增长 利好 000001.SZ"),
        dedup_similarity=False,
    )
    second_events = _event_ids_for_news(news_id)

    assert first["inserted"] is True
    with session_scope() as session:
        object_refs = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT r.id, r.object_type, a.object_type AS asset_type, a.storage_backend
                    FROM news_articles n
                    JOIN news_object_refs r ON r.news_id = n.id
                    JOIN object_assets a ON a.id = r.asset_id
                    WHERE (n.id = :news_id OR n.legacy_news_id = :news_id)
                      AND r.object_type IN ('raw_json', 'web_snapshot')
                    """
                ),
                {"news_id": news_id},
            ).mappings().all()
        ]
    refs_by_type = {row["object_type"]: row for row in object_refs}
    assert refs_by_type["raw_json"]["asset_type"] == "raw_news_json"
    assert refs_by_type["web_snapshot"]["asset_type"] == "web_snapshot_html"
    assert refs_by_type["raw_json"]["storage_backend"] in {"local", "s3", "minio"}
    assert refs_by_type["web_snapshot"]["storage_backend"] in {"local", "s3", "minio"}
    assert first_events
    assert second["updated"] is True
    assert second["news"]["id"] == news_id
    assert second["news"]["revision"] == 2
    assert second["news"]["title"].endswith("二期订单重大增长")
    assert second["invalidated"]["events"] >= 1
    assert second_events
    assert set(second_events).isdisjoint(first_events)


def test_source_unavailable_preserves_evidence_but_retraction_filters_news(news_workspace: NewsWorkspace) -> None:
    unavailable = save_news_item(
        _item(
            news_workspace,
            title=f"{news_workspace.marker} 来源短暂失效仍保留",
            url=f"https://example.test/{news_workspace.marker}/unavailable",
            content="来源短暂失效 但已抓取证据 000001.SZ",
        ),
        dedup_similarity=False,
    )
    retracted = save_news_item(
        _item(
            news_workspace,
            title=f"{news_workspace.marker} 明确撤回",
            url=f"https://example.test/{news_workspace.marker}/retracted",
            content="这条新闻随后被来源明确撤回 000001.SZ",
        ),
        dedup_similarity=False,
    )

    unavailable_row = mark_news_source_unavailable(int(unavailable["news"]["id"]), reason="HTTP 404")
    retracted_row = retract_news_item(int(retracted["news"]["id"]), reason="source retracted")
    listed_titles = {row["title"] for row in list_news(limit=20, source=news_workspace.source)}
    holding_titles = {
        row["title"]
        for row in list_holding_related_news(
            ts_codes=[news_workspace.ts_code],
            account_id=news_workspace.account_id,
            limit=20,
        )["news"]
    }

    assert unavailable_row["source_status"] == "SOURCE_UNAVAILABLE"
    assert retracted_row["source_status"] == "RETRACTED"
    assert unavailable["news"]["title"] in listed_titles
    assert retracted["news"]["title"] not in listed_titles
    assert unavailable["news"]["title"] in holding_titles
    assert retracted["news"]["title"] not in holding_titles
    assert _event_ids_for_news(int(retracted["news"]["id"])) == []


def test_news_retention_deletes_unreferenced_but_preserves_report_references(news_workspace: NewsWorkspace) -> None:
    referenced = save_news_item(
        _item(
            news_workspace,
            title=f"{news_workspace.marker} 被历史报告引用",
            url=f"https://example.test/{news_workspace.marker}/referenced",
            content="历史报告引用 000001.SZ",
            days_ago=500,
        ),
        dedup_similarity=False,
    )
    unreferenced = save_news_item(
        _item(
            news_workspace,
            title=f"{news_workspace.marker} 未被引用旧新闻",
            url=f"https://example.test/{news_workspace.marker}/unreferenced",
            content="未被引用 000001.SZ",
            days_ago=500,
        ),
        dedup_similarity=False,
    )
    referenced_id = int(referenced["news"]["id"])
    unreferenced_id = int(unreferenced["news"]["id"])
    with session_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO reports (report_type, title, content_markdown, status)
                VALUES (:report_type, :title, :content_markdown, 'READY')
                """
            ),
            {
                "report_type": news_workspace.source,
                "title": f"{news_workspace.marker} historical report",
                "content_markdown": f"历史报告引用 news_id={referenced_id}",
            },
        )

    result = purge_old_news(retention_days=365, preserve_report_references=True, source=news_workspace.source)
    with session_scope() as session:
        remaining = {
            int(row["id"])
            for row in session.execute(
                text("SELECT COALESCE(legacy_news_id, id) AS id FROM news_articles WHERE source = :source"),
                {"source": news_workspace.source},
            ).mappings().all()
        }

    assert result["deleted"] == 1
    assert referenced_id in result["preserved_report_references"]
    assert referenced_id in remaining
    assert unreferenced_id not in remaining
