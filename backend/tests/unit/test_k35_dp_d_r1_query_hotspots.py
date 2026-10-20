from __future__ import annotations

from datetime import date, datetime, timezone
import json
import re
from typing import Any

import pytest

from src.repositories.risk_model_repository_parts import factor_returns
from src.services.data_sync import timescale_migration_audit_service as diff_service
from src.services.news import news_search_service


pytestmark = pytest.mark.unit


def _ready_check(table: str, latest: str) -> dict[str, Any]:
    return {
        "target_table": table,
        "status": "ok",
        "target_count": 10,
        "details": {
            "target": {
                "latest": latest,
                "count_mode": "coverage_summary_ready",
            }
        },
    }


def test_diff_union_uses_per_arm_literal_month_bounds_before_order_limit(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch(sql: str, params: dict[str, Any]):
        captured.update(sql=sql, params=params)
        return []

    monkeypatch.setattr(diff_service, "fetch_all", fake_fetch)
    diff_service._postgres_sample_rows_batch(
        [
            _ready_check("ts_daily_quotes", "2026-07-20"),
            _ready_check("ts_stock_fund_flow_minutes", "2026-06-30T15:00:00+08:00"),
        ],
        limit=25,
    )

    sql = captured["sql"]
    assert sql.count(" UNION ALL ") == 1
    assert sql.count("LIMIT :limit") == 2
    assert "trade_date >= DATE '2026-07-01'" in sql
    assert "trade_date < DATE '2026-08-01'" in sql
    assert "trade_time >= DATE '2026-06-01'" in sql
    assert "trade_time < DATE '2026-07-01'" in sql
    for arm in sql.split(" UNION ALL "):
        assert arm.index("WHERE") < arm.index("ORDER BY") < arm.index("LIMIT")
    assert captured["params"] == {"limit": 25}


def test_attribution_materialized_query_is_one_bounded_primitive(monkeypatch) -> None:
    captured: list[tuple[str, dict[str, Any]]] = []

    def fake_fetch(sql: str, params: dict[str, Any]):
        captured.append((sql, params))
        return [
            {
                "trade_date": date(2026, 7, 2),
                "requested_prior_trade_date": date(2026, 7, 1),
                "prior_trade_date": date(2026, 7, 1),
                "ts_code": "000001.SZ",
                "ret": 0.0,
                "market_ret": -0.01,
                "sample_count": 5000,
                "query_version": factor_returns.ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION,
                "updated_at": datetime(2026, 7, 22, tzinfo=timezone.utc),
            },
            {
                "trade_date": date(2026, 7, 2),
                "requested_prior_trade_date": date(2026, 7, 1),
                "prior_trade_date": date(2026, 7, 1),
                "ts_code": "000002.SZ",
                "ret": None,
                "market_ret": -0.01,
                "sample_count": 5000,
                "query_version": factor_returns.ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION,
                "updated_at": datetime(2026, 7, 22, tzinfo=timezone.utc),
            },
        ]

    monkeypatch.setattr(factor_returns, "fetch_all", fake_fetch)
    result = factor_returns.load_attribution_return_panels_between(
        previous_by_date={date(2026, 7, 2): date(2026, 7, 1)},
        ts_codes=["000002.sz", "000001.SZ", "000001.SZ"],
    )

    assert len(captured) == 1
    sql, params = captured[0]
    assert "ts_daily_quotes" not in sql
    assert "ts_adj_factors" not in sql
    assert "ts_daily_basic" not in sql
    assert sql.count("daily_returns") == 2
    assert "attribution_market_returns" in sql
    assert "previous_row.trade_date = pair.prior_trade_date" in sql
    assert "SUM(" not in sql and "GROUP BY" not in sql
    assert "unnest(CAST(:ts_codes AS text[]))" in sql
    assert re.search(r"\b(current_date|previous_date)\s+date\b", sql, re.IGNORECASE) is None
    assert "SELECT panel_date, prior_trade_date" in sql
    assert "pair.panel_date AS trade_date" in sql
    assert "current_row.trade_date = pair.panel_date" in sql
    assert json.loads(params["date_pairs"]) == [
        {"panel_date": "2026-07-02", "prior_trade_date": "2026-07-01"}
    ]
    assert params["ts_codes"] == ["000001.SZ", "000002.SZ"]
    assert result[date(2026, 7, 2)]["rows"][0]["ret"] == 0.0
    assert result[date(2026, 7, 2)]["rows"][0]["excess_ret"] == 0.01
    assert result[date(2026, 7, 2)]["rows"][1]["excess_ret"] is None
    assert result[date(2026, 7, 2)]["total_count"] == 5000


def _selected_news(news_id: int = 9) -> dict[str, Any]:
    moment = datetime(2026, 7, 22, 8, tzinfo=timezone.utc)
    return {
        "id": news_id,
        "legacy_news_id": None,
        "title": "alpha",
        "summary": "summary",
        "content": "body",
        "source": "unit",
        "url": None,
        "published_at": moment,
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
        "created_at": moment,
        "updated_at": moment,
        "matched_ts_codes": [],
        "is_read": False,
        "bookmarked": False,
        "hidden": False,
        "user_note": None,
        "_effective_event_time": moment,
        "max_link_confidence": 0.0,
        "text_rank": 0.5,
        "title_similarity": 0.4,
        "summary_similarity": 0.3,
        "title_hit": 1,
        "summary_hit": 1,
        "search_score": 1.0,
        "ranking_score": 1.1,
    }


def test_news_query_splits_index_candidates_then_recomputes_exact_rank(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    row = _selected_news()

    def fake_fetch(sql: str, params: dict[str, Any]):
        calls.append((sql, params))
        return [row] if "a.id = ANY(:page_ids)" in sql else [row]

    monkeypatch.setattr(news_search_service, "fetch_all", fake_fetch)
    result = news_search_service.search_news_articles(query="alpha", limit=1)

    assert len(calls) == 2
    sql = calls[0][0]
    assert "candidate.search_vector @@ plainto_tsquery" in sql
    assert "candidate.title ILIKE '%' || :query || '%'" in sql
    assert "candidate.summary ILIKE '%' || :query || '%'" in sql
    assert "candidate.title % :query" in sql
    assert "similarity(candidate.title, :query) > 0.08" in sql
    assert "set_config('pg_trgm.similarity_threshold', '0.08', true)" in sql
    assert sql.count("\n                UNION\n") == 3
    assert sql.count("LIMIT :candidate_limit") == 4
    assert calls[0][1]["candidate_limit"] == 5000
    assert "candidate_link_stats AS MATERIALIZED" in sql
    assert "GROUP BY link.news_id" in sql
    assert "LEFT JOIN LATERAL" not in sql
    assert "JOIN news_articles a ON a.id = candidate.id" in sql
    assert "ORDER BY ranking_score DESC, _effective_event_time DESC, id DESC" in sql
    assert "INTERVAL" not in sql and "published_at >=" not in sql
    assert result["items"][0]["postgres_news_id"] == 9
