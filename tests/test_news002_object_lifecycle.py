from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from src.config.settings import settings
from src.infrastructure.postgres import postgres_health, session_scope
from src.services.news.news_dedup_service import register_news_object_ref
from src.services.news.news_lifecycle_service import (
    cleanup_expired_news_objects,
    mark_postgres_news_source_unavailable,
    retract_postgres_news,
    set_news_object_retention,
)
from src.services.news_service import list_news
from src.services.providers.object_storage_service import (
    list_news_object_refs,
    list_object_assets,
    list_visible_news_object_refs,
    list_visible_news_object_refs_for_news_ids,
    read_object_asset_content,
    store_bytes,
)


pytestmark = pytest.mark.slow


@pytest.fixture()
def object_lifecycle_workspace(tmp_path, monkeypatch):
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")
    monkeypatch.setattr(settings, "object_storage_backend", "local")
    monkeypatch.setattr(settings, "object_storage_local_root", tmp_path / "objects")
    marker = f"news002obj_{uuid.uuid4().hex[:10]}"
    with session_scope() as session:
        news_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO news_articles (
                        legacy_news_id, title, summary, content, source,
                        news_type, source_status, revision
                    )
                    VALUES (
                        :legacy_news_id, :title, 'summary', 'content',
                        :source, 'stock', 'ACTIVE', 1
                    )
                    RETURNING id
                    """
                ),
                {"legacy_news_id": 9300001, "title": marker, "source": marker},
            ).scalar_one()
        )
        session.execute(
            text(
                """
                INSERT INTO news_source_links (news_id, source, url, url_hash, source_status)
                VALUES (:news_id, :source, 'https://example.test/news', :source, 'ACTIVE')
                """
            ),
            {"news_id": news_id, "source": marker},
        )
    try:
        yield {"marker": marker, "news_id": news_id, "root": tmp_path / "objects"}
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})
            session.execute(text("DELETE FROM object_assets WHERE metadata->>'test_marker' = :marker"), {"marker": marker})


def test_db002e_local_object_store_and_news_ref_cleanup(object_lifecycle_workspace) -> None:
    asset = store_bytes(
        b"%PDF test object",
        object_type="announcement_pdf",
        filename="notice.pdf",
        retention_days=1,
        metadata={"test_marker": object_lifecycle_workspace["marker"]},
    )
    ref = register_news_object_ref(
        news_id=object_lifecycle_workspace["news_id"],
        asset_id=int(asset["id"]),
        object_type="announcement_pdf",
        object_path=asset["object_path"],
        storage_backend=asset["storage_backend"],
        content_hash=asset["content_hash"],
        byte_size=asset["byte_size"],
        metadata={"test_marker": object_lifecycle_workspace["marker"]},
    )

    assert asset["storage_backend"] == "local"
    assert object_lifecycle_workspace["root"].exists()
    assert ref["asset_id"] == asset["id"]

    assets = list_object_assets(object_type="announcement_pdf", q=object_lifecycle_workspace["marker"], limit=10)
    refs = list_news_object_refs(news_id=object_lifecycle_workspace["news_id"], q=object_lifecycle_workspace["marker"], limit=10)
    assert any(row["id"] == asset["id"] for row in assets["items"])
    assert any(row["id"] == ref["id"] for row in refs["items"])
    content = read_object_asset_content(int(asset["id"]))
    assert b"".join(content["data"]) == b"%PDF test object"
    assert content["content_type"] == "application/pdf"

    set_news_object_retention(news_id=object_lifecycle_workspace["news_id"], retention_days=-1)
    dry_run = cleanup_expired_news_objects(dry_run=True)
    cleanup = cleanup_expired_news_objects(dry_run=False)

    assert ref["id"] in dry_run["expired_refs"]
    assert cleanup["deleted_refs"] >= 1
    with session_scope() as session:
        ref_status = session.execute(
            text("SELECT status FROM news_object_refs WHERE id = :id"),
            {"id": ref["id"]},
        ).scalar_one()
        asset_status = session.execute(
            text("SELECT status FROM object_assets WHERE id = :id"),
            {"id": asset["id"]},
        ).scalar_one()
    assert ref_status == "deleted"
    assert asset_status == "deleted"


def test_news002c_visible_evidence_refs_hide_raw_news_json(object_lifecycle_workspace) -> None:
    marker = object_lifecycle_workspace["marker"]
    news_id = object_lifecycle_workspace["news_id"]
    public_asset = store_bytes(
        f"<html>{marker}</html>".encode("utf-8"),
        object_type="web_snapshot_html",
        filename="snapshot.html",
        content_type="text/html; charset=utf-8",
        retention_days=1,
        metadata={"test_marker": marker},
    )
    raw_asset = store_bytes(
        f'{{"marker":"{marker}"}}'.encode("utf-8"),
        object_type="raw_news_json",
        filename="raw.json",
        content_type="application/json",
        retention_days=1,
        metadata={"test_marker": marker},
    )
    register_news_object_ref(
        news_id=news_id,
        asset_id=int(public_asset["id"]),
        object_type="web_snapshot",
        object_path=public_asset["object_path"],
        storage_backend=public_asset["storage_backend"],
        content_hash=public_asset["content_hash"],
        byte_size=public_asset["byte_size"],
        metadata={"test_marker": marker},
    )
    register_news_object_ref(
        news_id=news_id,
        asset_id=int(raw_asset["id"]),
        object_type="raw_json",
        object_path=raw_asset["object_path"],
        storage_backend=raw_asset["storage_backend"],
        content_hash=raw_asset["content_hash"],
        byte_size=raw_asset["byte_size"],
        metadata={"test_marker": marker},
    )

    visible = list_visible_news_object_refs(news_id=news_id, limit=10)
    assert [row["object_type"] for row in visible["items"]] == ["web_snapshot"]
    assert visible["items"][0]["asset_id"] == public_asset["id"]

    by_news = list_visible_news_object_refs_for_news_ids([news_id], per_news_limit=10)
    assert [row["object_type"] for row in by_news[news_id]] == ["web_snapshot"]

    rows = list_news(limit=10, source=marker)
    assert rows
    assert [row["object_type"] for row in rows[0]["evidence_refs"]] == ["web_snapshot"]


def test_news002e_source_unavailable_and_retracted_update_source_links(object_lifecycle_workspace) -> None:
    unavailable = mark_postgres_news_source_unavailable(
        object_lifecycle_workspace["news_id"],
        reason="HTTP 404",
    )
    with session_scope() as session:
        status = session.execute(
            text("SELECT source_status FROM news_source_links WHERE news_id = :news_id"),
            {"news_id": object_lifecycle_workspace["news_id"]},
        ).scalar_one()
    assert unavailable["source_status"] == "SOURCE_UNAVAILABLE"
    assert status == "SOURCE_UNAVAILABLE"

    retracted = retract_postgres_news(object_lifecycle_workspace["news_id"], reason="source retracted")
    with session_scope() as session:
        status = session.execute(
            text("SELECT source_status FROM news_source_links WHERE news_id = :news_id"),
            {"news_id": object_lifecycle_workspace["news_id"]},
        ).scalar_one()
    assert retracted["source_status"] == "RETRACTED"
    assert status == "RETRACTED"
