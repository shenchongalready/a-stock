from __future__ import annotations

import os
import time as time_module
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from src.services.event_query import impacts as impact_queries
from src.workflows import event_driven_news_workflow as event_workflow
from src.workflows import event_driven_news_orchestration as orchestration
from src.workflows.stock_analysis import investment


pytestmark = pytest.mark.unit
_SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_orchestration_normalizes_one_round_ids_for_impacts_and_report() -> None:
    captured: dict[str, Any] = {}

    def create_impacts(event_ids: list[str]) -> dict[str, Any]:
        captured["impact_event_ids"] = event_ids
        return {"created": 1, "skipped": 1, "degrade_reasons": []}

    def save_report(impacts: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        captured["report_event_ids"] = kwargs["event_ids"]
        return {"report_id": 1}

    result = orchestration.run_event_driven_news_workflow_impl(
        sync_sources=["unit"],
        limit_per_source=2,
        news_limit=10,
        write_report=True,
        family_id=None,
        user_id=None,
        account_id=None,
        portfolio_id=None,
        include_market_signals=False,
        validate_market=False,
        checkpoint=None,
        sync_news_fn=lambda **_kwargs: {"results": []},
        extract_events_fn=lambda **_kwargs: {
            "event_ids": [" event-A ", "event-B", "event-A", "", None, 7, "bad\x00id", "x" * 121],
            "degrade_reasons": [],
        },
        create_impacts_fn=create_impacts,
        sync_market_signals_fn=lambda **_kwargs: {},
        validate_impacts_fn=lambda **_kwargs: {},
        save_report_fn=save_report,
    )

    assert captured["impact_event_ids"] == ["event-A", "event-B"]
    assert captured["report_event_ids"] == ["event-A", "event-B"]
    assert result["report"] == {"report_id": 1}


def test_report_query_is_one_bounded_query_for_only_requested_event_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    expected = [{"event_title": "A only", "ts_code": "000001.SZ"}]

    def fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((sql, params))
        return expected

    monkeypatch.setattr(impact_queries, "fetch_all", fetch)
    rows = impact_queries.list_recent_event_impacts_for_report(
        event_ids=[" round-A ", "round-A", "", None, 9, "bad\x00id", "x" * 121],
        limit=300,
    )

    assert rows == expected
    assert len(calls) == 1
    sql, params = calls[0]
    assert params == {"event_ids": ["round-A"], "limit": 30}
    assert "i.event_id = ANY(:event_ids)" in sql
    assert "mapping_status') IS DISTINCT FROM 'PROPOSED'" in sql
    assert sql.index("i.event_id = ANY(:event_ids)") < sql.index("ORDER BY i.id DESC") < sql.index("LIMIT :limit")


def test_event_report_content_accepts_existing_impact_but_not_another_round(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def rows_for_round(*, event_ids: list[str] | None, limit: int) -> list[dict[str, Any]]:
        assert event_ids == ["event-A"]
        assert limit == 30
        return [
            {
                "event_title": "A existing impact",
                "event_type": "policy",
                "polarity": "positive",
                "stock_name": "A股",
                "ts_code": "000001.SZ",
                "impact_level": "direct",
                "final_confidence": 0.8,
                "impact_path": "A path",
                "risks": "A risk",
            }
        ]

    monkeypatch.setattr(event_workflow, "list_recent_event_impacts_for_report", rows_for_round)
    monkeypatch.setattr(
        event_workflow,
        "assess_required_datasets",
        lambda *_args, **_kwargs: {"status": "fresh", "grade": "A", "reasons": []},
    )
    monkeypatch.setattr(
        event_workflow,
        "save_report",
        lambda **kwargs: captured.update(kwargs) or {"id": 91, "file_path": "report.md"},
    )

    result = event_workflow._save_event_report(
        {"created": 0, "skipped": 1},
        event_ids=["event-A"],
        family_id=None,
        user_id=None,
        account_id=None,
    )

    assert result and result["report_id"] == 91
    assert "A existing impact" in captured["content_markdown"]
    assert "event-B" not in captured["content_markdown"]


@pytest.mark.parametrize(
    "event_ids,limit",
    [
        pytest.param(None, 30, id="none"),
        pytest.param([], 30, id="empty"),
        pytest.param(["", " ", None, 7, "bad\x00id", "x" * 121], 30, id="all-bad"),
        pytest.param(["event-A"], 0, id="zero-limit"),
    ],
)
def test_report_empty_or_bad_ids_execute_zero_sql(
    monkeypatch: pytest.MonkeyPatch,
    event_ids: Any,
    limit: int,
) -> None:
    calls = 0

    def fetch(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        nonlocal calls
        calls += 1
        return []

    monkeypatch.setattr(impact_queries, "fetch_all", fetch)

    assert impact_queries.list_recent_event_impacts_for_report(event_ids=event_ids, limit=limit) == []
    assert calls == 0


def test_event_window_includes_as_of_and_prior_six_days_but_excludes_neighbors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start, end = investment._recent_event_window("2026-07-15")
    samples = [
        {"id": 1, "event_time": datetime(2026, 7, 8, 23, 59, tzinfo=_SHANGHAI), "created_at": None},
        {"id": 2, "event_time": datetime(2026, 7, 9, 0, 0, tzinfo=_SHANGHAI), "created_at": None},
        {"id": 3, "event_time": datetime(2026, 7, 15, 23, 59, tzinfo=_SHANGHAI), "created_at": None},
        {"id": 4, "event_time": datetime(2026, 7, 16, 0, 0, tzinfo=_SHANGHAI), "created_at": None},
        {"id": 5, "event_time": None, "created_at": datetime(2026, 7, 10, 12, 0, tzinfo=_SHANGHAI)},
    ]
    captured: dict[str, Any] = {}

    def fetch(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update({"sql": sql, "params": params})
        return [
            row
            for row in samples
            if params["window_start"] <= (row["event_time"] or row["created_at"]) < params["window_end"]
        ]

    monkeypatch.setattr(impact_queries, "fetch_all", fetch)
    rows = impact_queries.list_event_impacts(
        ts_code="000001.sz",
        limit=8,
        window_start=start,
        window_end=end,
    )

    assert start == datetime(2026, 7, 9, 0, 0, tzinfo=_SHANGHAI)
    assert end == datetime(2026, 7, 16, 0, 0, tzinfo=_SHANGHAI)
    assert [row["id"] for row in rows] == [2, 3, 5]
    assert captured["params"] == {
        "limit": 8,
        "ts_code": "000001.SZ",
        "window_start": start,
        "window_end": end,
    }
    sql = captured["sql"]
    assert "COALESCE(e.event_time, i.created_at) >= :window_start" in sql
    assert "COALESCE(e.event_time, i.created_at) < :window_end" in sql
    assert sql.index(":window_start") < sql.index("ORDER BY COALESCE(i.final_confidence, 0) DESC")
    assert sql.index(":window_end") < sql.index("LIMIT :limit")
    assert "mapping_status') IS DISTINCT FROM 'PROPOSED'" in sql
    assert "string_agg(DISTINCT CAST(l.source AS VARCHAR), ',')" in sql


def test_list_event_impacts_default_call_keeps_unbounded_legacy_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        impact_queries,
        "fetch_all",
        lambda sql, params: captured.update({"sql": sql, "params": params}) or [],
    )

    assert impact_queries.list_event_impacts(ts_code="000001.sz", limit=8) == []

    assert captured["params"] == {"limit": 8, "ts_code": "000001.SZ"}
    assert ":window_start" not in captured["sql"]
    assert ":window_end" not in captured["sql"]
    assert "ORDER BY COALESCE(i.final_confidence, 0) DESC, i.id DESC" in captured["sql"]


def test_missing_market_date_fallback_is_stable_across_process_timezones() -> None:
    fixed_utc = datetime(2026, 7, 18, 16, 30, tzinfo=timezone.utc)
    original_tz = os.environ.get("TZ")
    windows: list[tuple[datetime, datetime]] = []
    try:
        for process_tz in (None, "UTC", "Pacific/Honolulu", "Asia/Tokyo"):
            if process_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = process_tz
            if hasattr(time_module, "tzset"):
                time_module.tzset()
            windows.append(investment._recent_event_window(None, now_utc=fixed_utc))
    finally:
        if original_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original_tz
        if hasattr(time_module, "tzset"):
            time_module.tzset()

    assert len(set(windows)) == 1
    assert windows[0] == (
        datetime(2026, 7, 13, 0, 0, tzinfo=_SHANGHAI),
        datetime(2026, 7, 20, 0, 0, tzinfo=_SHANGHAI),
    )


def test_stock_analysis_uses_price_context_date_and_one_event_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qfq_meta = {
        "degraded": False,
        "degrade_reasons": [],
        "missing_adj_factor_count": 0,
    }
    monkeypatch.setattr(
        investment,
        "complete_qfq_rows",
        lambda _data: (
            [
                {
                    "trade_date": "2026-07-15",
                    "close_adj": 10,
                    "high_adj": 11,
                    "low_adj": 9,
                    "raw_close": 10,
                }
            ],
            qfq_meta,
        ),
    )
    monkeypatch.setattr(investment, "_safe_context", lambda *_args, **_kwargs: {"ok": False})
    monkeypatch.setattr(investment, "list_news", lambda **_kwargs: [])
    monkeypatch.setattr(investment, "list_announcement_insights", lambda *_args, **_kwargs: [])
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        investment,
        "list_event_impacts",
        lambda **kwargs: calls.append(kwargs) or [],
    )

    state: dict[str, Any] = {
        "ts_code": "000001.SZ",
        "quotes": [],
        "adjusted_quotes": {"ok": True, "data": {}},
        "indicators": {},
    }
    investment.load_investment_context_node(state)

    assert len(calls) == 1
    assert calls[0] == {
        "ts_code": "000001.SZ",
        "limit": 8,
        "window_start": datetime(2026, 7, 9, 0, 0, tzinfo=_SHANGHAI),
        "window_end": datetime(2026, 7, 16, 0, 0, tzinfo=_SHANGHAI),
    }
    assert state["investment_context"]["price"]["latest_trade_date"] == "2026-07-15"
