from __future__ import annotations

from typing import Any

import pytest

from src.services.news.models import NewsItem


pytestmark = pytest.mark.unit


def _item(title: str) -> NewsItem:
    return NewsItem(
        title=title,
        summary=None,
        content=title,
        source="cls",
        url="https://www.cls.cn/detail/new-item",
        published_at=None,
    )


def test_recent_exact_title_catches_twin_beyond_200_fillers(monkeypatch) -> None:
    import src.services.news.store as store

    existing_titles = [f"填充新闻{i}" for i in range(201)]
    existing_titles.append("Ａ股　重要快讯")  # 模拟孪生条已滚出原最新 200 行窗
    captured: dict[str, Any] = {}

    def fake_fetch_val(sql: str, params: dict[str, Any]) -> bool:
        captured.update(sql=sql, params=params)
        return any(
            store._normalize_exact_title(existing) == params["normalized_title"]
            for existing in existing_titles
        )

    monkeypatch.setattr(store, "fetch_val", fake_fetch_val)

    assert len(existing_titles) > 200
    assert store._is_recent_exact_title_duplicate("A 股 重要快讯") is True
    assert "COALESCE(published_at, created_at) > now() - INTERVAL '72 hours'" in captured["sql"]
    assert "normalize(COALESCE(title, ''), NFKC)" in captured["sql"]
    assert "LIMIT 200" not in captured["sql"]
    assert captured["params"] == {"normalized_title": "A股重要快讯"}


def test_recent_exact_title_does_not_kill_different_title(monkeypatch) -> None:
    import src.services.news.store as store

    existing_titles = [f"填充新闻{i}" for i in range(205)] + ["A股另一条快讯"]

    def fake_fetch_val(_sql: str, params: dict[str, Any]) -> bool:
        return any(
            store._normalize_exact_title(existing) == params["normalized_title"]
            for existing in existing_titles
        )

    monkeypatch.setattr(store, "fetch_val", fake_fetch_val)

    assert store._is_recent_exact_title_duplicate("A股重要快讯") is False


def test_save_news_item_applies_exact_gate_before_fuzzy_gate(monkeypatch) -> None:
    import src.services.news.store as store

    monkeypatch.setattr(store, "enrich_news_entities", lambda item: item)
    monkeypatch.setattr(store, "_apply_source_defaults", lambda item: item)
    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(store, "_postgres_news_by_url_hash", lambda _url_hash: None)
    monkeypatch.setattr(store, "_is_recent_exact_title_duplicate", lambda _title: True)
    monkeypatch.setattr(
        store,
        "_is_similar_to_existing_postgres",
        lambda *_args, **_kwargs: pytest.fail("exact duplicate must short-circuit the fuzzy 200-row gate"),
    )

    result = store.save_news_item(_item("A股重要快讯"), dedup_similarity=False, process_downstream=False)

    assert result == {
        "inserted": False,
        "updated": False,
        "news": None,
        "reason": "title_exact_recent_duplicate",
    }


def test_fuzzy_similarity_gate_remains_limited_to_latest_200(monkeypatch) -> None:
    import src.services.news.store as store

    captured: dict[str, str] = {}

    def fake_fetch_all(sql: str) -> list[dict[str, str]]:
        captured["sql"] = sql
        return []

    monkeypatch.setattr(store, "fetch_all", fake_fetch_all)

    assert store._is_similar_to_existing_postgres("任意标题") is False
    assert "ORDER BY id DESC" in captured["sql"]
    assert "LIMIT 200" in captured["sql"]
