from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from src.repositories.risk_model_repository_parts import factor_exposures, factor_returns
from src.services.data_sync import daily_returns_service
from src.services.news import news_search_service


pytestmark = pytest.mark.unit


_MIGRATION = Path("alembic/versions/20260722_113_attribution_market_returns.py")


def test_migration_113_builds_exact_rebuildable_continuous_session_primitive() -> None:
    source = _MIGRATION.read_text(encoding="utf-8")

    assert 'revision: str = "20260722_113"' in source
    assert 'down_revision: str | None = "20260722_112"' in source
    assert '"attribution_market_returns"' in source
    for column in (
        '"trade_date"',
        '"prior_trade_date"',
        '"market_ret"',
        '"sample_count"',
        '"query_version"',
        '"updated_at"',
    ):
        assert column in source
    assert "LAG(cal_date::date) OVER (ORDER BY cal_date)" in source
    assert "prior_row.trade_date = open_day.prior_trade_date" in source
    assert "current_row.total_mv > 0" in source
    assert "SUM(ret * total_mv) / NULLIF(SUM(total_mv), 0)" in source
    assert "COUNT(*)::integer AS sample_count" in source
    assert "attribution_market_returns_v1" in source
    assert 'op.execute("ANALYZE attribution_market_returns")' in source
    assert "rebuildable" in source
    downgrade = source.split("def downgrade()", 1)[1]
    assert 'op.drop_table("attribution_market_returns")' in downgrade
    assert "daily_returns" not in downgrade


def test_daily_refresh_rebuilds_attribution_primitive_with_daily_rows_transaction(monkeypatch) -> None:
    executed: list[tuple[int, str]] = []
    scope_index = 0

    class Result:
        rowcount = 3

    class Session:
        def __init__(self, index: int) -> None:
            self.index = index

        def execute(self, clause, params=None):
            executed.append((self.index, str(clause)))
            return Result()

    class Scope:
        def __init__(self, index: int) -> None:
            self.index = index

        def __enter__(self):
            return Session(self.index)

        def __exit__(self, *_args):
            return False

    def scope_factory():
        nonlocal scope_index
        current = scope_index
        scope_index += 1
        return Scope(current)

    monkeypatch.setattr(daily_returns_service, "session_scope", scope_factory)
    daily_returns_service.refresh_daily_returns()

    daily_scope = "\n".join(sql for index, sql in executed if index == 0)
    market_scope = "\n".join(sql for index, sql in executed if index == 1)
    assert "DELETE FROM daily_returns" in daily_scope
    assert "INSERT INTO attribution_market_returns" in daily_scope
    assert "prior_row.trade_date = open_day.prior_trade_date" in daily_scope
    assert factor_returns.ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION in daily_scope
    assert "INSERT INTO market_returns" not in daily_scope
    assert "INSERT INTO market_returns" in market_scope


def _market_row(**updates: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "trade_date": date(2026, 7, 2),
        "requested_prior_trade_date": date(2026, 7, 1),
        "prior_trade_date": date(2026, 7, 1),
        "market_ret": 0.0,
        "sample_count": 2,
        "query_version": factor_returns.ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION,
        "updated_at": datetime(2026, 7, 22, tzinfo=timezone.utc),
        "ts_code": "000001.SZ",
        "ret": 0.0,
    }
    row.update(updates)
    return row


def test_attribution_return_read_is_date_code_bounded_and_preserves_zero(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch(sql: str, params: dict[str, Any]):
        captured.update(sql=sql, params=params)
        return [_market_row()]

    monkeypatch.setattr(factor_returns, "fetch_all", fake_fetch)
    result = factor_returns.load_attribution_return_panels_between(
        previous_by_date={date(2026, 7, 2): date(2026, 7, 1)},
        ts_codes=["000001.sz", "000001.SZ"],
    )

    sql = captured["sql"]
    assert sql.count("daily_returns") == 2
    assert "unnest(CAST(:ts_codes AS text[]))" in sql
    assert "current_row.trade_date = pair.panel_date" in sql
    assert "previous_row.trade_date = pair.prior_trade_date" in sql
    assert "attribution_market_returns" in sql
    assert "SUM(" not in sql and "GROUP BY" not in sql
    assert captured["params"]["ts_codes"] == ["000001.SZ"]
    assert result[date(2026, 7, 2)]["rows"] == [
        {
            "ts_code": "000001.SZ",
            "ret": 0.0,
            "market_ret": 0.0,
            "excess_ret": 0.0,
        }
    ]


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [_market_row(query_version="old")],
        [_market_row(prior_trade_date=date(2026, 6, 30))],
        [_market_row(sample_count=0)],
        [_market_row(updated_at=None)],
    ],
)
def test_attribution_primitive_missing_stale_or_wrong_version_is_unavailable(
    monkeypatch,
    rows: list[dict[str, Any]],
) -> None:
    monkeypatch.setattr(factor_returns, "fetch_all", lambda *_args, **_kwargs: rows)
    with pytest.raises(
        factor_returns.AttributionMarketReturnsUnavailable,
        match="attribution market returns unavailable",
    ):
        factor_returns.load_attribution_return_panels_between(
            previous_by_date={date(2026, 7, 2): date(2026, 7, 1)},
            ts_codes=["000001.SZ"],
        )


def test_exposure_context_pushes_attribution_universe_without_changing_default(monkeypatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        factor_exposures,
        "fetch_all",
        lambda sql, params: calls.append((sql, params)) or [],
    )

    factor_exposures.load_exposure_panel_context_between(
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 2),
    )
    factor_exposures.load_exposure_panel_context_between(
        start_date=date(2026, 7, 1),
        end_date=date(2026, 7, 2),
        ts_codes=["000002.sz", "000001.SZ", "000001.sz"],
    )

    assert "ts_codes" not in calls[0][1]
    assert "b.ts_code = ANY" not in calls[0][0]
    assert "b.ts_code = ANY(CAST(:ts_codes AS text[]))" in calls[1][0]
    assert calls[1][1]["ts_codes"] == ["000001.SZ", "000002.SZ"]


def test_news_query_bounds_each_filtered_arm_and_aggregates_links_once(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch(sql: str, params: dict[str, Any]):
        captured.update(sql=sql, params=params)
        return []

    monkeypatch.setattr(news_search_service, "fetch_all", fake_fetch)
    news_search_service.search_news_articles(
        user_id=17,
        query="公司",
        ts_code="000001.sz",
        source="unit",
        sentiment="positive",
        impact_level="high",
        news_type="announcement",
        limit=20,
    )

    sql = captured["sql"]
    assert captured["params"]["candidate_limit"] == 5000
    assert sql.count("LIMIT :candidate_limit") == 4
    arms = (
        "fts_candidates",
        "title_candidates",
        "summary_candidates",
        "similarity_candidates",
    )
    for index, arm in enumerate(arms):
        start = sql.index(f"{arm} AS MATERIALIZED")
        end = sql.index(
            f"{arms[index + 1]} AS MATERIALIZED" if index + 1 < len(arms) else "search_candidates AS MATERIALIZED",
            start,
        )
        arm_sql = sql[start:end]
        for condition in (
            "candidate.source_status",
            "filtered_link.news_id = candidate.id",
            "candidate.source = :source",
            "candidate.sentiment = :sentiment",
            "candidate.impact_level = :impact_level",
            "candidate.news_type = :news_type",
            "candidate_state.hidden",
        ):
            assert condition in arm_sql
            assert arm_sql.index(condition) < arm_sql.index("LIMIT :candidate_limit")
        assert arm_sql.index("ORDER BY") < arm_sql.index("LIMIT :candidate_limit")
    assert sql.count("SELECT id FROM") == 4
    assert "candidate_link_stats AS MATERIALIZED" in sql
    assert "GROUP BY link.news_id" in sql
    assert "LEFT JOIN candidate_link_stats" in sql
    assert "LEFT JOIN LATERAL" not in sql
    assert "ORDER BY ranking_score DESC, _effective_event_time DESC, id DESC" in sql
