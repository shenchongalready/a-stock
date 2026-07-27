from __future__ import annotations

import base64
import copy
import itertools
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from src.services.event import event_factor_service as factor
from src.services.event import event_narrative_service as narrative
from src.services.event_query import graph_lifecycle, impacts, news_candidates
from src.services.news import news_search_service as search
from src.services.news import news_lifecycle_service as lifecycle
from src.services.news import store


def _search_row(news_id: int, *, score: float, when: datetime) -> dict[str, Any]:
    return {
        "id": news_id,
        "legacy_news_id": None,
        "title": f"title-{news_id}",
        "summary": None,
        "content": None,
        "source": "unit",
        "url": None,
        "published_at": when,
        "news_type": "other",
        "language": "zh",
        "country": "CN",
        "sentiment": None,
        "impact_level": None,
        "credibility_score": 0.5,
        "source_type": "media",
        "source_confidence": 0.5,
        "source_status": "ACTIVE",
        "revision": 1,
        "created_at": when,
        "updated_at": when,
        "_effective_event_time": when,
        "max_link_confidence": 0,
        "matched_ts_codes": [],
        "is_read": False,
        "bookmarked": False,
        "hidden": False,
        "user_note": None,
        "text_rank": 0,
        "title_similarity": 0,
        "summary_similarity": 0,
        "title_hit": 0,
        "summary_hit": 0,
        "search_score": score,
        "ranking_score": score,
    }


def test_query_search_uses_score_time_id_cursor_and_binds_query(monkeypatch):
    when = datetime(2026, 7, 21, 8, tzinfo=timezone.utc)
    captured: list[tuple[str, dict[str, Any]]] = []
    pages = [
        [_search_row(9, score=2.0, when=when), _search_row(8, score=2.0, when=when), _search_row(7, score=1.0, when=when)],
        [_search_row(7, score=1.0, when=when)],
    ]
    rows_by_id = {row["id"]: row for page in pages for row in page}

    def fake_fetch(sql: str, params: dict[str, Any]):
        if "a.id = ANY(:page_ids)" in sql:
            return [rows_by_id[item] for item in params["page_ids"]]
        captured.append((sql, dict(params)))
        return pages[len(captured) - 1]

    monkeypatch.setattr(search, "fetch_all", fake_fetch)
    first = search.search_news_articles(query="  alpha  ", limit=2)
    assert "ORDER BY ranking_score DESC, _effective_event_time DESC, id DESC" in captured[0][0]
    decoded = search._decode_query_cursor(first["next_cursor"], query="alpha")
    assert decoded == {"ranking_score": "2.0", "event_time": when.isoformat(), "id": 8}

    second = search.search_news_articles(query="alpha", limit=2, cursor=first["next_cursor"])
    assert [item["postgres_news_id"] for item in second["items"]] == [7]
    assert captured[1][1]["cursor_ranking_score"] == "2.0"
    assert captured[1][1]["cursor_id"] == 8
    with pytest.raises(ValueError, match="invalid news cursor"):
        search.search_news_articles(query="beta", cursor=first["next_cursor"])
    assert len(captured) == 2


def _raw_query_cursor(payload: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii")


def test_null_search_vector_scores_are_finite_and_page_without_gaps(monkeypatch):
    when = datetime(2026, 7, 21, 8, tzinfo=timezone.utc)
    captured: list[tuple[str, dict[str, Any]]] = []
    pages = [
        [
            _search_row(5, score=0.0, when=when),
            _search_row(4, score=0.0, when=when),
            _search_row(3, score=0.0, when=when),
        ],
        [_search_row(3, score=0.0, when=when)],
    ]
    rows_by_id = {row["id"]: row for page in pages for row in page}

    def fake_fetch(sql: str, params: dict[str, Any]):
        if "a.id = ANY(:page_ids)" in sql:
            return [rows_by_id[item] for item in params["page_ids"]]
        captured.append((sql, dict(params)))
        return pages[len(captured) - 1]

    monkeypatch.setattr(search, "fetch_all", fake_fetch)
    first = search.search_news_articles(query="vectorless", limit=2)
    second = search.search_news_articles(query="vectorless", limit=2, cursor=first["next_cursor"])

    assert [item["postgres_news_id"] for item in first["items"] + second["items"]] == [5, 4, 3]
    assert first["has_more"] is True and second["has_more"] is False
    assert search._decode_query_cursor(first["next_cursor"], query="vectorless")["ranking_score"] == "0.0"
    sql = captured[0][0]
    assert "ts_rank_cd(a.search_vector" in sql
    assert "THEN 0.0::double precision" in sql
    assert sql.count("AS double precision") >= 3
    assert "ORDER BY ranking_score DESC, _effective_event_time DESC, id DESC" in sql


@pytest.mark.parametrize(
    "score",
    [None, 1.0, "NaN", "Infinity", "-Infinity", "not-a-number", "1_000", ""],
)
def test_query_cursor_rejects_non_finite_or_fake_scores_before_sql(monkeypatch, score):
    when = datetime(2026, 7, 21, 8, tzinfo=timezone.utc)
    cursor = _raw_query_cursor(
        {"v": 1, "query": "alpha", "ranking_score": score, "event_time": when.isoformat(), "id": 7}
    )
    monkeypatch.setattr(search, "fetch_all", lambda *_args, **_kwargs: pytest.fail("bad cursor reached SQL"))
    with pytest.raises(ValueError, match="^invalid news cursor$"):
        search.search_news_articles(query="alpha", cursor=cursor)


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), -float("inf"), "fake"])
def test_query_cursor_encoder_rejects_invalid_scores(value):
    with pytest.raises(ValueError, match="^invalid news cursor$"):
        search._encode_query_cursor(
            query="alpha",
            ranking_score=value,
            event_time=datetime(2026, 7, 21, 8, tzinfo=timezone.utc),
            news_id=7,
        )


def test_query_cursor_scope_and_shape_fail_as_safe_http_400(monkeypatch):
    from fastapi import HTTPException
    from src.api import news_event_routes

    when = datetime(2026, 7, 21, 8, tzinfo=timezone.utc)
    malformed = [
        _raw_query_cursor({"v": 1, "query": "beta", "ranking_score": "1.0", "event_time": when.isoformat(), "id": 7}),
        _raw_query_cursor({"v": 9, "query": "alpha", "ranking_score": "1.0", "event_time": when.isoformat(), "id": 7}),
        _raw_query_cursor({"v": 1, "query": "alpha", "ranking_score": "1.0", "event_time": "bad", "id": 7}),
        "truncated!",
    ]
    monkeypatch.setattr(search, "fetch_all", lambda *_args, **_kwargs: pytest.fail("bad cursor reached SQL"))
    for cursor in malformed:
        with pytest.raises(HTTPException) as captured:
            news_event_routes.search_news_api(
                q="alpha",
                cursor=cursor,
                limit=2,
                source=None,
                sentiment=None,
                impact_level=None,
                ts_code=None,
                news_type=None,
                include_hidden=False,
                user=SimpleNamespace(id=1),
            )
        assert captured.value.status_code == 400
        assert captured.value.detail == "invalid news cursor"
        assert "Traceback" not in captured.value.detail and "SELECT" not in captured.value.detail


def test_empty_query_keeps_legacy_order_and_cursor_bytes(monkeypatch):
    when = datetime(2026, 7, 21, 8, tzinfo=timezone.utc)
    captured: dict[str, Any] = {}
    rows = [_search_row(5, score=0.0, when=when), _search_row(4, score=0.0, when=when)]

    def fake_fetch(sql: str, params: dict[str, Any]):
        if "a.id = ANY(:page_ids)" in sql:
            return [row for row in rows if row["id"] in params["page_ids"]]
        captured.update(sql=sql, params=dict(params))
        return rows

    monkeypatch.setattr(search, "fetch_all", fake_fetch)
    result = search.search_news_articles(query="  ", limit=1)
    assert "ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC" in captured["sql"]
    assert "ORDER BY ranking_score DESC" not in captured["sql"]
    assert result["next_cursor"] == search._encode_cursor(when, 5)
    assert result["query"] is None
    assert "_effective_event_time" not in result["items"][0]


def test_event_level_is_order_independent_and_unknown_is_lower():
    rows = [{"event_level": "L3"}, {"event_level": "L1"}, {"event_level": "L2"}]
    assert {narrative._highest_impact(list(order)) for order in itertools.permutations(rows)} == {"L1"}
    assert narrative._highest_impact([{"event_level": "custom"}, {"event_level": "L3"}]) == "L3"
    assert narrative._highest_impact([{"event_level": "custom-a"}, {"event_level": "custom-b"}]) == "custom-b"


def test_direct_targets_and_explicit_id_reads_enforce_source_and_link_qualification(monkeypatch):
    captured: list[str] = []
    monkeypatch.setattr(impacts, "fetch_all", lambda sql, params: captured.append(sql) or [])
    impacts.direct_stock_targets_for_event("event-1")
    direct_sql = captured.pop()
    assert "source_status" in direct_sql and "RETRACTED" in direct_sql
    assert "ambiguous_unresolved" in direct_sql and "llm_rejected" in direct_sql
    assert "::boolean" not in direct_sql

    monkeypatch.setattr(news_candidates, "fetch_all", lambda sql, params: captured.append(sql) or [])
    news_candidates.list_news_for_event_extraction_by_legacy_ids([1])
    news_candidates.list_news_for_event_extraction_by_postgres_ids([1])
    assert all("source_status" in sql and "RETRACTED" in sql for sql in captured)


class _Rows:
    def __init__(self, rows: list[Any] | None = None, *, rowcount: int = 0):
        self._rows = rows or []
        self.rowcount = rowcount

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _GraphSession:
    def __init__(
        self,
        *,
        orphan_ids: list[str],
        target_links: list[dict[str, Any]] | None = None,
        fail_on: str | None = None,
        failure: BaseException | None = None,
    ):
        self.orphan_ids = orphan_ids
        self.target_links = (
            target_links if target_links is not None else [{"id": 10, "event_id": "event-a"}]
        )
        self.fail_on = fail_on
        self.failure = failure or RuntimeError("graph cleanup failed")
        self.sql: list[str] = []
        self.session_ids: list[int] = []

    def execute(self, statement: Any, params: dict[str, Any] | None = None):
        sql = str(statement)
        self.sql.append(sql)
        self.session_ids.append(id(self))
        if self.fail_on is not None and self.fail_on in sql:
            raise self.failure
        if "SELECT id, event_id" in sql:
            return _Rows(self.target_links)
        if "SELECT e.event_id" in sql:
            return _Rows([(event_id,) for event_id in self.orphan_ids])
        if sql.lstrip().startswith("SET LOCAL"):
            return _Rows()
        if "UPDATE event_narratives" in sql:
            return _Rows(rowcount=1)
        if sql.lstrip().startswith("DELETE"):
            return _Rows(rowcount=1)
        raise AssertionError(sql)


def test_graph_detach_preserves_shared_event_and_deletes_only_target_link():
    session = _GraphSession(orphan_ids=[])
    result = graph_lifecycle.detach_news_source_and_cleanup_orphans(session, postgres_news_id=7)
    assert result == {"events": 0, "links": 1, "entities": 0, "impacts": 0, "returns": 0, "narratives": 0}
    assert not any(sql.lstrip().startswith("SET") for sql in session.sql)
    assert sum("DELETE FROM event_source_links" in sql for sql in session.sql) == 1
    deletes = [sql for sql in session.sql if sql.lstrip().startswith("DELETE")]
    assert not any("ts_event_returns" in sql or "event_records" in sql for sql in deletes)


def test_graph_detach_without_source_link_never_sets_timescale_guard():
    session = _GraphSession(orphan_ids=["event-a"], target_links=[])

    result = graph_lifecycle.detach_news_source_and_cleanup_orphans(session, postgres_news_id=7)

    assert result == {
        "events": 0,
        "links": 0,
        "entities": 0,
        "impacts": 0,
        "returns": 0,
        "narratives": 0,
    }
    assert not any(sql.lstrip().startswith("SET") for sql in session.sql)
    assert not any(sql.lstrip().startswith("DELETE") for sql in session.sql)


def test_graph_detach_cleans_returns_impacts_entities_narratives_and_orphan_record():
    session = _GraphSession(orphan_ids=["event-a"])
    result = graph_lifecycle.detach_news_source_and_cleanup_orphans(session, postgres_news_id=7)
    assert result == {"events": 1, "links": 2, "entities": 1, "impacts": 1, "returns": 1, "narratives": 1}
    set_indexes = [index for index, sql in enumerate(session.sql) if sql.lstrip().startswith("SET LOCAL")]
    assert len(set_indexes) == 1
    assert "timescaledb.max_tuples_decompressed_per_dml_transaction = 0" in session.sql[set_indexes[0]]
    assert set(session.session_ids) == {id(session)}

    ordered_operations = [
        "SET LOCAL",
        "DELETE FROM ts_event_returns",
        "DELETE FROM event_stock_impacts",
        "DELETE FROM event_entities",
        "DELETE FROM event_source_links WHERE event_id",
        "UPDATE event_narratives",
        "DELETE FROM event_records",
    ]
    positions = [
        next(index for index, sql in enumerate(session.sql) if operation in sql)
        for operation in ordered_operations
    ]
    assert positions == sorted(positions)
    assert any("json_array_elements_text" in sql for sql in session.sql)


def test_graph_detach_set_local_failure_stops_all_orphan_deletes_and_propagates():
    failure = RuntimeError("set local rejected")
    session = _GraphSession(orphan_ids=["event-a"], fail_on="SET LOCAL", failure=failure)

    with pytest.raises(RuntimeError, match="set local rejected") as captured:
        graph_lifecycle.detach_news_source_and_cleanup_orphans(session, postgres_news_id=7)

    assert captured.value is failure
    assert sum(sql.lstrip().startswith("SET LOCAL") for sql in session.sql) == 1
    assert not any("DELETE FROM ts_event_returns" in sql for sql in session.sql)
    assert not any("DELETE FROM event_stock_impacts" in sql for sql in session.sql)


@pytest.mark.parametrize(
    "fail_on,forbidden_after",
    [
        ("DELETE FROM ts_event_returns", "DELETE FROM event_stock_impacts"),
        ("DELETE FROM event_entities", "DELETE FROM event_source_links WHERE event_id"),
        ("UPDATE event_narratives", "DELETE FROM event_records"),
    ],
)
def test_graph_detach_dml_failure_propagates_without_later_writes(
    fail_on: str,
    forbidden_after: str,
):
    failure = RuntimeError(f"failed: {fail_on}")
    session = _GraphSession(orphan_ids=["event-a"], fail_on=fail_on, failure=failure)

    with pytest.raises(RuntimeError, match="^failed:") as captured:
        graph_lifecycle.detach_news_source_and_cleanup_orphans(session, postgres_news_id=7)

    assert captured.value is failure
    assert sum(sql.lstrip().startswith("SET LOCAL") for sql in session.sql) == 1
    assert not any(forbidden_after in sql for sql in session.sql)


def _validation(value: float, *, verdict: str = "confirmed") -> dict[str, Any]:
    return {
        "status": "validated",
        "verdict": verdict,
        "score": 0.8,
        "horizons": {
            horizon: {"available": True, "return_pct": value}
            for horizon in ("T+1", "T+3", "T+5")
        },
    }


def test_event_factor_direction_adjusts_returns_only_and_preserves_counts_and_shape():
    rows = [
        {"impact_direction": "positive", "market_validation": _validation(2.0)},
        {"impact_direction": "negative", "market_validation": _validation(-3.0)},
        {"impact_direction": "positive", "market_validation": _validation(0.0, verdict="contradicted")},
        {"impact_direction": "neutral", "market_validation": _validation(100.0, verdict="contradicted")},
        {"impact_direction": "unknown", "market_validation": _validation(-100.0, verdict="contradicted")},
    ]
    result = factor._summarize_bucket("x", rows)
    assert result["samples"] == 5 and result["validated"] == 5
    assert result["confirmed"] == 2 and result["contradicted"] == 3
    assert result["win_rate"] == 0.4
    assert result["avg_t1_return_pct"] == 1.6667
    assert result["t1_positive_rate"] == 0.6667
    assert set(result) == set(factor._empty_bucket("x")) | {"effectiveness"}


def test_atomic_impact_insert_uses_caller_session_and_defers_fanout(monkeypatch):
    calls: list[str] = []

    class _InsertResult:
        def mappings(self):
            return self

        def one_or_none(self):
            return {"id": 91}

    class _Session:
        def execute(self, statement: Any, params: dict[str, Any] | None = None):
            calls.append(str(statement))
            return _InsertResult()

    import src.services.action_queue_producers as producers

    monkeypatch.setattr(producers, "produce_event_hits", lambda **kwargs: calls.append("fanout"))
    inserted = impacts.insert_event_impact(
        {
            "event_id": "event-a",
            "ts_code": "000001.SZ",
            "stock_name": "平安银行",
            "impact_direction": "positive",
            "impact_level": "direct",
            "impact_path": "unit",
            "mapping_confidence": 0.8,
            "final_confidence": 0.8,
            "market_validation": {},
            "reasoning": "unit",
            "risks": "unit",
            "metadata": {},
        },
        session=_Session(),
        fanout=False,
    )
    assert inserted == {"id": 91, "_fanout_eligible": True}
    assert len(calls) == 1 and "INSERT INTO event_stock_impacts" in calls[0]


def test_revision_callback_failure_rolls_back_single_transaction(monkeypatch):
    state = {"rolled_back": False, "committed": False}

    class _ArticleResult:
        def mappings(self):
            return self

        def one(self):
            return {
                "id": 7,
                "legacy_news_id": 70,
                "source": "unit",
                "source_type": "media",
                "content_hash": "new",
            }

    class _Session:
        def execute(self, statement: Any, params: dict[str, Any] | None = None):
            return _ArticleResult()

    session = _Session()

    @contextmanager
    def fake_scope():
        try:
            yield session
        except Exception:
            state["rolled_back"] = True
            raise
        else:
            state["committed"] = True

    monkeypatch.setattr(store, "session_scope", fake_scope)
    import src.services.news.news_entity_linking_service as linking
    import src.services.news.news_pg_writer_service as writer

    monkeypatch.setattr(linking, "get_name_matcher", lambda active: (None, None))
    monkeypatch.setattr(writer, "stock_maps", lambda active: ({}, {}))
    monkeypatch.setattr(writer, "replace_links", lambda *args, **kwargs: None)
    monkeypatch.setattr(writer, "upsert_version_and_source", lambda *args, **kwargs: None)
    monkeypatch.setattr(writer, "refresh_article_search_vector", lambda *args, **kwargs: None)

    item = store.NewsItem(
        title="revision",
        summary=None,
        content="new",
        source="unit",
        url=None,
        published_at=None,
    )

    def fail_graph(active: Any, row: dict[str, Any], link: dict[str, Any]):
        assert active is session
        raise RuntimeError("new graph failed")

    before = copy.deepcopy(item)
    assert store._upsert_postgres_news_item(
        item,
        url_hash="hash",
        content_hash="new",
        atomic_graph_replace=fail_graph,
    ) is None
    assert state == {"rolled_back": True, "committed": False}
    assert item == before


def test_revision_success_replaces_old_and_new_graph_inside_upsert_callback(monkeypatch):
    calls: list[tuple[str, Any]] = []
    session = object()
    item = store.NewsItem(
        title="revision",
        summary="new",
        content="new",
        source="unit",
        url="https://unit/revision",
        published_at=None,
        related_ts_codes="000001.SZ",
    )
    monkeypatch.setattr(store, "enrich_news_entities", lambda value: value)
    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(
        store,
        "_postgres_news_by_url_hash",
        lambda value: {"id": 7, "legacy_news_id": 70, "content_hash": "old"},
    )

    def fake_upsert(value: Any, **kwargs: Any):
        callback = kwargs["atomic_graph_replace"]
        row = {
            "id": 7,
            "legacy_news_id": 70,
            "content_hash": "new",
            "source": "unit",
            "source_type": "media",
        }
        callback(session, row, row)
        calls.append(("upsert_commit", session))
        return row

    monkeypatch.setattr(store, "_upsert_postgres_news_item", fake_upsert)
    monkeypatch.setattr(store, "_register_raw_news_object", lambda *args, **kwargs: None)
    monkeypatch.setattr(store, "_register_web_snapshot_object", lambda *args, **kwargs: None)
    monkeypatch.setattr(graph_lifecycle, "detach_news_source_and_cleanup_orphans", lambda active, **kwargs: calls.append(("detach", active)) or {"events": 1, "links": 1, "entities": 1, "impacts": 1})

    import src.services.event.event_extractor_service as extractor
    import src.workflows.event_driven_news_workflow as workflow

    monkeypatch.setattr(extractor, "get_mapping_snapshot", lambda **kwargs: {})

    class _Outcome:
        created = 1
        skipped = 0
        event_ids = ["new-event"]

    monkeypatch.setattr(
        extractor,
        "_extract_event_from_row",
        lambda news, mapping, **kwargs: calls.append(("publish", kwargs["session"])) or _Outcome(),
    )
    monkeypatch.setattr(
        workflow,
        "create_impacts_for_events",
        lambda event_ids, **kwargs: calls.append(("impacts", kwargs["session"]))
        or {"created": len(event_ids), "_deferred_fanout": []},
    )
    result = store.save_news_item(item, dedup_similarity=False)
    assert calls == [
        ("detach", session),
        ("publish", session),
        ("impacts", session),
        ("upsert_commit", session),
    ]
    assert result["updated"] is True and result["invalidated"] == {"events": 1, "links": 1, "entities": 1, "impacts": 1}
    assert result["event_result"]["events"]["event_ids"] == ["new-event"]


def test_retraction_status_and_graph_cleanup_share_one_transaction(monkeypatch):
    calls: list[tuple[str, Any]] = []

    class _UpdateResult:
        def __init__(self, row: dict[str, Any] | None = None):
            self.row = row

        def mappings(self):
            return self

        def one_or_none(self):
            return self.row

    class _Session:
        def execute(self, statement: Any, params: dict[str, Any] | None = None):
            sql = str(statement)
            calls.append(("sql", sql))
            if "RETURNING *" in sql:
                return _UpdateResult({"id": 7, "legacy_news_id": 70, "source_status": "RETRACTED"})
            return _UpdateResult()

    session = _Session()

    @contextmanager
    def fake_scope():
        yield session

    monkeypatch.setattr(lifecycle, "session_scope", fake_scope)
    monkeypatch.setattr(
        graph_lifecycle,
        "detach_news_source_and_cleanup_orphans",
        lambda active, **kwargs: calls.append(("graph", active))
        or {"events": 1, "links": 1, "entities": 1, "impacts": 1, "returns": 1, "narratives": 1},
    )
    result = lifecycle.retract_postgres_news(7)
    assert [kind for kind, _ in calls] == ["sql", "sql", "graph"]
    assert calls[-1][1] is session
    assert result["_invalidated_event_graph"]["returns"] == 1
