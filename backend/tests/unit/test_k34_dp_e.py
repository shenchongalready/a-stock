from __future__ import annotations

import hashlib
import inspect
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from src.services.news.models import NewsItem


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def _item(index: int, *, title: str | None = None, url: str | None = None) -> NewsItem:
    unique = hashlib.sha256(str(index).encode()).hexdigest()
    return NewsItem(
        title=title or f"新闻{unique}",
        summary=None,
        content=f"正文{unique}",
        source="cls",
        url=url or f"https://example.test/{index}",
        published_at=None,
    )


def test_prepare_batch_uses_two_bounded_reads_for_one_hundred_items(monkeypatch) -> None:
    import src.services.news.store as store

    calls: list[tuple[str, dict[str, Any] | None]] = []

    def fake_fetch_all(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        calls.append((sql, params))
        return []

    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(store, "fetch_all", fake_fetch_all)
    context = store.prepare_news_batch_dedup([_item(index) for index in range(100)])

    assert len(calls) == 2
    assert "a.url_hash = ANY(CAST(:url_hashes AS text[]))" in calls[0][0]
    assert "= ANY(CAST(:normalized_titles AS text[]))" in calls[0][0]
    assert "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'" in calls[0][0]
    assert "INTERVAL '72 hours'" in calls[0][0]
    assert "ORDER BY id DESC" in calls[1][0] and "LIMIT 200" in calls[1][0]
    assert context.similarity_rows == []


def test_empty_provider_batch_performs_no_dedup_read(monkeypatch) -> None:
    import src.services.news.store as store

    monkeypatch.setattr(store, "_postgres_news_ready", lambda: pytest.fail("empty batch readiness query"))
    monkeypatch.setattr(store, "fetch_all", lambda *_args, **_kwargs: pytest.fail("empty batch dedup query"))
    context = store.prepare_news_batch_dedup([])
    assert context.existing_by_url_hash == {}


def test_batch_context_prevents_per_item_fallback_reads_and_preserves_first_wins(monkeypatch) -> None:
    import src.services.news.store as store

    calls: list[str] = []
    inserted: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)

    def fake_fetch_all(sql: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        calls.append(sql)
        return []

    def fake_upsert(item: NewsItem, *, url_hash: str, content_hash: str, **_kwargs: Any) -> dict[str, Any]:
        row = {
            "id": len(inserted) + 1,
            "title": item.title,
            "url_hash": url_hash,
            "content_hash": content_hash,
            "published_at": item.published_at,
            "created_at": now,
            "source_status": "ACTIVE",
        }
        inserted.append(row)
        return row

    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(store, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(store, "enrich_news_entities", lambda item: item)
    monkeypatch.setattr(store, "_apply_source_defaults", lambda item: item)
    monkeypatch.setattr(store, "_upsert_postgres_news_item", fake_upsert)
    monkeypatch.setattr(store, "_postgres_news_by_url_hash", lambda *_: pytest.fail("URL fallback query"))
    monkeypatch.setattr(store, "_is_recent_exact_title_duplicate", lambda *_: pytest.fail("exact fallback query"))
    monkeypatch.setattr(store, "_is_similar_to_existing_postgres", lambda *_args, **_kwargs: pytest.fail("fuzzy fallback query"))

    first = _item(1, title="Ａ股　重大消息", url="https://example.test/first")
    twin = _item(2, title="A股重大消息", url="https://example.test/twin")
    context = store.prepare_news_batch_dedup([first, twin])
    first_result = store.save_news_item(first, process_downstream=False, dedup_context=context)
    twin_result = store.save_news_item(twin, process_downstream=False, dedup_context=context)

    assert len(calls) == 2
    assert first_result["inserted"] is True
    assert twin_result["reason"] == "title_exact_recent_duplicate"
    assert len(inserted) == 1


def test_one_hundred_item_save_path_keeps_dedup_reads_at_two(monkeypatch) -> None:
    import src.services.news.store as store

    reads: list[str] = []
    inserted: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    items = [_item(index) for index in range(100)]

    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(store, "fetch_all", lambda sql, params=None: reads.append(sql) or [])
    monkeypatch.setattr(store, "enrich_news_entities", lambda item: item)
    monkeypatch.setattr(store, "_apply_source_defaults", lambda item: item)

    def fake_upsert(item: NewsItem, *, url_hash: str, content_hash: str, **_kwargs: Any) -> dict[str, Any]:
        row = {
            "id": len(inserted) + 1,
            "title": item.title,
            "url_hash": url_hash,
            "content_hash": content_hash,
            "created_at": now,
        }
        inserted.append(row)
        return row

    monkeypatch.setattr(store, "_upsert_postgres_news_item", fake_upsert)
    context = store.prepare_news_batch_dedup(items)
    outcomes = [
        store.save_news_item(item, process_downstream=False, dedup_context=context)
        for item in items
    ]
    assert len(reads) == 2
    assert len(inserted) == 100
    assert all(outcome["inserted"] is True for outcome in outcomes)


def test_url_match_keeps_revision_priority_over_title_gates(monkeypatch) -> None:
    import src.services.news.store as store

    item = _item(4, title="标题已被另一来源占用", url="https://example.test/revision")
    url_hash = store._url_hash(item.url, item.title)
    old_row = {
        "id": 7,
        "url_hash": url_hash,
        "title": "旧标题",
        "content_hash": "old",
        "created_at": datetime.now(timezone.utc),
    }
    match_rows = [
        {**old_row, "_match_kind": "url", "_normalized_title": None},
        {
            "id": 8,
            "url_hash": "other",
            "title": item.title,
            "content_hash": "other",
            "created_at": datetime.now(timezone.utc),
            "_match_kind": "title",
            "_normalized_title": store._normalize_exact_title(item.title),
        },
    ]
    fetch_calls = iter([match_rows, [{"id": 8, "title": item.title}]])
    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(store, "fetch_all", lambda *_args, **_kwargs: next(fetch_calls))
    monkeypatch.setattr(store, "enrich_news_entities", lambda value: value)
    monkeypatch.setattr(store, "_apply_source_defaults", lambda value: value)
    monkeypatch.setattr(
        store,
        "_upsert_postgres_news_item",
        lambda value, **kwargs: {
            **old_row,
            "title": value.title,
            "content_hash": kwargs["content_hash"],
        },
    )

    context = store.prepare_news_batch_dedup([item])
    result = store.save_news_item(item, process_downstream=False, dedup_context=context)

    assert result["updated"] is True
    assert result["reason"] == "content_revision"


def test_similarity_pool_rolls_by_id_and_stays_bounded() -> None:
    from src.services.news.batch_dedup import build_batch_context

    context = build_batch_context([], [{"id": row_id, "title": str(row_id)} for row_id in range(200, 0, -1)])
    context.remember_saved(
        url_hash="new",
        row={
            "id": 201,
            "url_hash": "new",
            "title": "new",
            "created_at": datetime.now(timezone.utc),
        },
        prior_row=None,
    )
    assert len(context.similarity_rows) == 200
    assert context.similarity_rows[0] == (201, "new")
    assert all(row_id != 1 for row_id, _ in context.similarity_rows)


def test_single_and_global_factor_queries_keep_stable_effective_time_key(monkeypatch) -> None:
    import src.services.event_query.impacts as impacts

    captured: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        impacts,
        "fetch_all",
        lambda sql, params=None: captured.append((sql, params or {})) or [],
    )
    impacts.list_event_impacts_for_factor_stats(days=365, limit=7)
    impacts.list_event_impacts_for_factor_stats(ts_code="600519.SH", days=365, limit=7)

    assert len(captured) == 2
    for sql, _ in captured:
        assert "selected_impacts AS MATERIALIZED" in sql
        assert sql.count("ORDER BY i.effective_time DESC, i.id DESC") == 2
        assert "JOIN event_records" in sql[sql.index("LIMIT :limit") :]
        assert "SELECT i.*" not in sql
def test_impact_writer_sets_effective_time_without_extra_read(monkeypatch) -> None:
    import src.services.event_query.impacts as impacts

    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        impacts,
        "fetch_one_returning",
        lambda sql, params: captured.update(sql=sql, params=params) or {"id": 91},
    )
    result = impacts.insert_event_impact(
        {"event_id": "evt-1", "ts_code": "600519.SH", "metadata": {}},
        fanout=False,
    )
    assert result and result["id"] == 91
    assert "effective_time, created_at" in captured["sql"]
    assert captured["sql"].count("CAST(:event_id AS VARCHAR(120))") == 2
    assert "FROM event_records" in captured["sql"]
    assert "COALESCE(" in captured["sql"] and "now()" in captured["sql"]


def test_impact_writer_session_and_conflict_paths_use_same_typed_insert(monkeypatch) -> None:
    import src.services.event_query.impacts as impacts

    class Result:
        def __init__(self, row: dict[str, Any] | None) -> None:
            self.row = row

        def mappings(self):
            return self

        def one_or_none(self):
            return self.row

    class Session:
        def __init__(self, row: dict[str, Any] | None) -> None:
            self.row = row
            self.sql: list[str] = []

        def execute(self, statement: Any, _params: dict[str, Any]):
            self.sql.append(str(statement))
            return Result(self.row)

    payload = {"event_id": "evt-session", "ts_code": "000001.SZ", "metadata": {}}
    success = Session({"id": 8})
    conflict = Session(None)
    assert impacts.insert_event_impact(payload, session=success, fanout=False) == {
        "id": 8,
        "_fanout_eligible": True,
    }
    assert impacts.insert_event_impact(payload, session=conflict, fanout=False) is None
    assert len(success.sql) == 1 and len(conflict.sql) == 1
    assert success.sql[0] == conflict.sql[0]
    assert success.sql[0].count("CAST(:event_id AS VARCHAR(120))") == 2

    fanout: list[int] = []
    monkeypatch.setattr(impacts, "fanout_event_hit", lambda _row, *, impact_id: fanout.append(impact_id))
    monkeypatch.setattr(impacts, "fetch_one_returning", lambda *_args, **_kwargs: None)
    assert impacts.insert_event_impact(payload, fanout=True) is None
    assert fanout == []


def test_event_upsert_updates_impact_projection_in_same_session() -> None:
    from src.services.event_query.records import upsert_extracted_event_pg

    class Result:
        @staticmethod
        def scalar_one_or_none() -> int:
            return 1

    class Session:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        def execute(self, statement: Any, params: dict[str, Any]) -> Result:
            self.calls.append((str(statement), params))
            return Result()

    session = Session()
    upsert_extracted_event_pg(
        event={"event_id": "evt-2", "event_time": "2026-07-21T10:00:00+08:00"},
        news={"postgres_news_id": 3, "legacy_news_id": 4, "source": "cls"},
        session=session,
    )
    sqls = [sql for sql, _ in session.calls]
    record_position = next(index for index, sql in enumerate(sqls) if "INSERT INTO event_records" in sql)
    projection_position = next(index for index, sql in enumerate(sqls) if "UPDATE event_stock_impacts impacts" in sql)
    assert record_position < projection_position
    assert "effective_time = COALESCE" in sqls[projection_position]
    assert session.calls[projection_position][1] == {"event_id": "evt-2"}


def test_migration_110_is_concurrent_bounded_and_rebuildable() -> None:
    source = (ROOT / "alembic/versions/20260721_110_news_event_dedup_factor_indexes.py").read_text()
    assert 'revision: str = "20260721_110"' in source
    assert 'down_revision: str | None = "20260721_109"' in source
    assert source.count("CREATE INDEX CONCURRENTLY") == 2
    assert "idx_news_active_norm_title_time" in source
    assert "normalize(COALESCE(title, ''), NFKC)" in source
    assert "COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'" in source
    assert "effective_time = COALESCE(events.event_time, impacts.created_at)" in source
    assert "WHERE effective_time IS NULL" in source
    assert "nullable=False" in source
    assert "INCLUDE (event_id)" in source
    assert "market_validation <> '{{}}'::jsonb" in source
    assert "ANALYZE news_articles" in source and "ANALYZE event_stock_impacts" in source
    assert "rebuildable projection" in source


def test_migration_111_adds_only_concurrent_global_factor_index() -> None:
    source_110 = (
        ROOT / "alembic/versions/20260721_110_news_event_dedup_factor_indexes.py"
    ).read_text()
    source = (
        ROOT / "alembic/versions/20260722_111_event_factor_global_time_index.py"
    ).read_text()
    upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0]
    downgrade = source.split("def downgrade()", 1)[1]

    assert 'revision: str = "20260722_111"' in source
    assert 'down_revision: str | None = "20260721_110"' in source
    assert source.count("CREATE INDEX CONCURRENTLY IF NOT EXISTS") == 1
    assert "idx_event_impacts_factor_global_time" in source
    assert "ON event_stock_impacts (effective_time DESC, id DESC)" in upgrade
    assert "WHERE market_validation IS NOT NULL" in upgrade
    assert "AND market_validation <> '{{}}'::jsonb" in upgrade
    assert "INCLUDE" not in source
    assert "autocommit_block()" in upgrade
    assert 'op.execute("ANALYZE event_stock_impacts")' in upgrade
    assert "DROP INDEX CONCURRENTLY IF EXISTS" in downgrade
    assert "autocommit_block()" in downgrade and downgrade.count("op.execute") == 1
    assert "idx_event_impacts_factor_code_time" in source_110
    assert "ON event_stock_impacts (ts_code, effective_time DESC, id DESC)" in source_110


def test_schema_keeps_existing_surface_without_copying_canonical_tables() -> None:
    source = (ROOT / "src/infrastructure/schema.py").read_text()
    assert "idx_news_active_norm_title_time" in source
    assert "CREATE TABLE IF NOT EXISTS event_stock_impacts" not in source


def test_public_factor_rows_do_not_add_effective_time_field() -> None:
    import src.services.event_query.impacts as impacts

    source = inspect.getsource(impacts.list_event_impacts_for_factor_stats)
    final_projection = source[source.rindex("SELECT i.id") :]
    assert "effective_time" not in final_projection.split("FROM selected_impacts", 1)[0]
