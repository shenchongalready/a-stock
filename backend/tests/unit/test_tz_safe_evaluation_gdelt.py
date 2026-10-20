from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import pytest

from src.services.news import models as news_models
from src.services.news.providers import GdeltProvider
from src.services.ops import recommendation_service
from src.services.providers import gdelt_client_service


SHANGHAI = ZoneInfo("Asia/Shanghai")


class _Result:
    def __init__(self, *, rows=None, row=None):
        self._rows = list(rows or [])
        self._row = row

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def one_or_none(self):
        return self._row


class _RecommendationSession:
    def __init__(self, rows):
        self.rows = rows
        self.calls: list[tuple[str, dict]] = []

    def execute(self, statement, params=None):
        sql = str(statement)
        bound = dict(params or {})
        self.calls.append((sql, bound))
        if sql.lstrip().startswith("SELECT"):
            return _Result(rows=self.rows)
        source = next(row for row in self.rows if row["id"] == bound["id"])
        return _Result(row={**source, "status": bound["status"], "actual_return": bound["actual_return"]})


def _install_recommendation_fakes(monkeypatch, rows, *, evaluation_date=date(2026, 7, 19)):
    session = _RecommendationSession(rows)

    @contextmanager
    def fake_scope():
        yield session

    price_calls: list[str] = []

    def fake_adjusted(ts_code, *, limit, mode):
        price_calls.append(ts_code)
        return {
            "rows": [
                {"trade_date": date(2026, 7, 17), "close_adj": 10.0},
                {"trade_date": date(2026, 7, 18), "close_adj": 11.0},
                {"trade_date": date(2026, 7, 19), "close_adj": 12.0},
            ]
        }

    monkeypatch.setattr(recommendation_service, "session_scope", fake_scope)
    monkeypatch.setattr(recommendation_service, "load_adjusted_quotes", fake_adjusted)
    monkeypatch.setattr(recommendation_service, "_shanghai_today", lambda: evaluation_date, raising=False)
    return session, price_calls


def _recommendation(rec_id: int, recommended_at, *, horizon_days=0, ts_code="000001.SZ"):
    return {
        "id": rec_id,
        "ts_code": ts_code,
        "action": "BUY",
        "status": "OPEN",
        "recommended_at": recommended_at,
        "horizon_days": horizon_days,
        "reference_price": 10.0,
    }


def test_aware_recommended_at_only_due_uses_shanghai_date_and_sql_gate(monkeypatch):
    rows = [_recommendation(1, datetime(2026, 7, 18, 16, 30, tzinfo=timezone.utc), horizon_days=0)]
    session, _ = _install_recommendation_fakes(monkeypatch, rows)

    result = recommendation_service.evaluate_recommendations(only_due=True)

    assert result["evaluated_count"] == 1
    select_sql, params = session.calls[0]
    assert "AT TIME ZONE 'Asia/Shanghai'" in select_sql
    assert "GREATEST(COALESCE(horizon_days, 30), 0)" in select_sql
    assert params == {"evaluation_date": date(2026, 7, 19)}


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2026, 7, 18, 16, 30, tzinfo=timezone.utc), date(2026, 7, 19)),
        (datetime(2026, 7, 19, 0, 30, tzinfo=SHANGHAI), date(2026, 7, 19)),
        ("2026-07-18T16:30:00Z", date(2026, 7, 19)),
        ("2026-07-19T00:30:00+08:00", date(2026, 7, 19)),
        (datetime(2026, 7, 19, 23, 30), date(2026, 7, 19)),
        (date(2026, 7, 19), date(2026, 7, 19)),
    ],
)
def test_recommended_at_projects_to_shanghai_business_date(value, expected):
    assert recommendation_service._shanghai_business_date(value) == expected


def test_same_instant_has_same_due_date_and_horizon_boundaries():
    adjusted = {
        "rows": [
            {"trade_date": date(2026, 7, 19), "close_adj": 10.0},
            {"trade_date": date(2026, 7, 20), "close_adj": 11.0},
        ]
    }
    utc_evidence = recommendation_service._recommendation_return_evidence(
        ts_code="000001.SZ",
        recommended_at=datetime(2026, 7, 18, 16, 30, tzinfo=timezone.utc),
        horizon_days=1,
        fallback_reference_price=None,
        adjusted=adjusted,
    )
    shanghai_evidence = recommendation_service._recommendation_return_evidence(
        ts_code="000001.SZ",
        recommended_at=datetime(2026, 7, 19, 0, 30, tzinfo=SHANGHAI),
        horizon_days=1,
        fallback_reference_price=None,
        adjusted=adjusted,
    )

    assert utc_evidence["due_date"] == shanghai_evidence["due_date"] == date(2026, 7, 20)
    rec_day = recommendation_service._shanghai_business_date("2026-07-18T16:30:00Z")
    assert rec_day + timedelta(days=0) <= date(2026, 7, 19)
    assert rec_day + timedelta(days=1) > date(2026, 7, 19)


def test_only_due_horizon_before_on_and_after_evaluation_day(monkeypatch):
    rows = [
        _recommendation(1, "2026-07-17T12:00:00+08:00", horizon_days=1),
        _recommendation(2, "2026-07-18T12:00:00+08:00", horizon_days=1),
        _recommendation(3, "2026-07-19T12:00:00+08:00", horizon_days=1),
    ]
    _install_recommendation_fakes(monkeypatch, rows)

    result = recommendation_service.evaluate_recommendations(only_due=True)

    assert result["evaluated_count"] == 2
    assert [detail["id"] for detail in result["details"]] == [1, 2]


def test_bad_recommended_at_skips_only_bad_row_and_same_code_stays_memoized(monkeypatch):
    rows = [
        _recommendation(1, "not-a-time"),
        _recommendation(2, "2026-07-18T16:30:00Z"),
        _recommendation(3, "2026-07-19T00:30:00+08:00"),
    ]
    _, price_calls = _install_recommendation_fakes(monkeypatch, rows)

    result = recommendation_service.evaluate_recommendations(only_due=True)

    assert result["evaluated_count"] == 2
    assert result["details"][0] == {"id": 1, "skipped": True, "reason": "invalid_recommended_at"}
    assert price_calls == ["000001.SZ"]


def test_only_due_false_keeps_unfiltered_query_and_response_shape(monkeypatch):
    rows = [_recommendation(7, "2026-07-19T08:00:00Z", horizon_days=0)]
    session, _ = _install_recommendation_fakes(monkeypatch, rows)

    result = recommendation_service.evaluate_recommendations(only_due=False)

    select_sql, params = session.calls[0]
    assert select_sql == "SELECT * FROM system_recommendations WHERE status = 'OPEN'"
    assert params == {}
    assert set(result) == {"evaluated_count", "details"}
    assert result["evaluated_count"] == 1


def test_gdelt_seen_date_is_utc_aware_and_projects_across_shanghai_midnight():
    seen = gdelt_client_service._parse_seen_date("20260718T160000Z")

    assert seen == datetime(2026, 7, 18, 16, 0, tzinfo=timezone.utc)
    assert seen.astimezone(SHANGHAI) == datetime(2026, 7, 19, 0, 0, tzinfo=SHANGHAI)
    assert recommendation_service._shanghai_business_date(seen) == date(2026, 7, 19)


def test_gdelt_legacy_unoffset_seen_date_has_explicit_utc_compatibility():
    assert gdelt_client_service._parse_seen_date("20260719 08:00:00") == datetime(
        2026, 7, 19, 8, 0, tzinfo=timezone.utc
    )


def test_gdelt_same_day_date_window_uses_full_utc_day(monkeypatch):
    captured: dict[str, str] = {}

    def fake_get(url, *, timeout):
        captured["url"] = url
        captured["timeout"] = timeout
        return b'{"articles": []}'

    monkeypatch.setattr(gdelt_client_service, "_http_get", fake_get)
    result = gdelt_client_service.fetch_gdelt_news(
        start_date="2026-07-19",
        end_date=date(2026, 7, 19),
    )

    params = parse_qs(urlparse(captured["url"]).query)
    assert result == []
    assert params["startdatetime"] == ["20260719000000"]
    assert params["enddatetime"] == ["20260719235959"]
    assert "timespan" not in params
    assert captured["timeout"] == 0.75


def test_gdelt_query_limit_timeout_and_dedup_semantics_stay_unchanged(monkeypatch):
    captured: dict[str, object] = {}

    def fake_get(url, *, timeout):
        captured.update(url=url, timeout=timeout)
        return (
            b'{"articles":['
            b'{"title":"A","url":"https://example.com/a","seendate":"20260719T080000Z"},'
            b'{"title":"A duplicate","url":"https://example.com/a","seendate":"20260719T080000Z"},'
            b'{"title":"B","url":"https://example.com/b","seendate":"20260719T090000Z"}'
            b']}'
        )

    monkeypatch.setattr(gdelt_client_service, "_http_get", fake_get)

    rows = gdelt_client_service.fetch_gdelt_news(query="custom query", limit=2, timespan="6h")

    params = parse_qs(urlparse(str(captured["url"])).query)
    assert [row["title"] for row in rows] == ["A", "B"]
    assert params["query"] == ["custom query"]
    assert params["maxrecords"] == ["2"]
    assert params["timespan"] == ["6h"]
    assert captured["timeout"] == 0.75


def test_gdelt_aware_datetime_bounds_convert_to_utc_exactly(monkeypatch):
    captured: dict[str, str] = {}
    monkeypatch.setattr(
        gdelt_client_service,
        "_http_get",
        lambda url, *, timeout: captured.setdefault("url", url) and b'{"articles": []}',
    )

    gdelt_client_service.fetch_gdelt_news(
        start_date="2026-07-19T08:15:30+08:00",
        end_date=datetime(2026, 7, 19, 9, 45, 15, tzinfo=SHANGHAI),
    )

    params = parse_qs(urlparse(captured["url"]).query)
    assert params["startdatetime"] == ["20260719001530"]
    assert params["enddatetime"] == ["20260719014515"]
    assert "timespan" not in params


@pytest.mark.parametrize(
    ("value", "end_of_day", "expected"),
    [
        (date(2026, 7, 19), False, datetime(2026, 7, 19, tzinfo=timezone.utc)),
        ("20260719", True, datetime(2026, 7, 19, 23, 59, 59, tzinfo=timezone.utc)),
        (datetime(2026, 7, 19, 8, 15, 30), False, datetime(2026, 7, 19, 8, 15, 30, tzinfo=timezone.utc)),
    ],
)
def test_gdelt_date_and_naive_datetime_compatibility_is_explicit_utc(value, end_of_day, expected):
    assert gdelt_client_service._coerce_datetime(value, end_of_day=end_of_day) == expected


@pytest.mark.parametrize(
    ("start_date", "end_date"),
    [("bad", "2026-07-19"), ("2026-07-19", None), (None, "2026-07-19")],
)
def test_gdelt_invalid_or_single_boundary_uses_timespan_without_half_window(monkeypatch, start_date, end_date):
    captured: dict[str, str] = {}
    monkeypatch.setattr(
        gdelt_client_service,
        "_http_get",
        lambda url, *, timeout: captured.setdefault("url", url) and b'{"articles": []}',
    )

    gdelt_client_service.fetch_gdelt_news(
        start_date=start_date,
        end_date=end_date,
        timespan="12h",
    )

    params = parse_qs(urlparse(captured["url"]).query)
    assert params["timespan"] == ["12h"]
    assert "startdatetime" not in params
    assert "enddatetime" not in params


def test_gdelt_provider_preserves_aware_instant_through_news_item(monkeypatch):
    seen = datetime(2026, 7, 19, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        gdelt_client_service,
        "_http_get",
        lambda url, *, timeout: (
            b'{"articles":[{"title":"GDELT event","url":"https://example.com/gdelt",'
            b'"seendate":"20260719T080000Z","language":"English",'
            b'"sourcecountry":"China","domain":"example.com"}]}'
        ),
    )

    item = GdeltProvider().fetch(limit=1)[0]

    assert item.published_at == seen
    assert item.published_at.astimezone(SHANGHAI) == datetime(2026, 7, 19, 16, 0, tzinfo=SHANGHAI)
    assert item.published_at.timestamp() == seen.timestamp()


def test_common_news_timestamp_preserves_offsets_and_legacy_wall_clock():
    aware = datetime(2026, 7, 19, 8, 0, tzinfo=timezone.utc)

    assert news_models._parse_timestamp(aware) is aware
    parsed_offset = news_models._parse_timestamp("2026-07-19T16:00:00+08:00")
    assert parsed_offset.tzinfo is not None
    assert parsed_offset.timestamp() == aware.timestamp()
    assert news_models._parse_timestamp("2026-07-19 16:00:00") == datetime(2026, 7, 19, 16, 0)
    assert news_models._parse_timestamp(aware.timestamp()) == aware


def test_production_paths_keep_timezone_guards_scoped_to_this_fix():
    root = Path(__file__).resolve().parents[2]
    recommendation_source = (root / "src/services/ops/recommendation_service.py").read_text()
    news_source = (root / "src/services/news/models.py").read_text()
    gdelt_source = (root / "src/services/providers/gdelt_client_service.py").read_text()

    assert "today_dt - recommended_at" not in recommendation_source
    assert "AT TIME ZONE 'Asia/Shanghai'" in recommendation_source
    assert ".replace(tzinfo=None)" not in news_source
    assert ".replace(tzinfo=None)" not in gdelt_source
