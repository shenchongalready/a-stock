from __future__ import annotations

import json
import os
import time
from datetime import UTC, date, datetime
from typing import Any

import pytest

from src.services.market import intraday_quote_service as service


pytestmark = pytest.mark.unit


def _point(price: float, *, amount: float | None = None) -> dict[str, Any]:
    return {
        "time": "09:30:00",
        "price": price,
        "avg_price": price,
        "volume": 100,
        "amount": amount,
    }


def _kline_row(day: str, price: float, *, amount: float = 1000.0) -> dict[str, str]:
    return {
        "day": f"{day} 09:30:00",
        "close": str(price),
        "volume": "100",
        "amount": str(amount),
    }


def _install_sources(
    monkeypatch: pytest.MonkeyPatch,
    *,
    kline: list[dict[str, Any]],
    sina: tuple[list[dict[str, Any]], date | None],
    tencent: tuple[list[dict[str, Any]], date | None],
) -> None:
    monkeypatch.setattr(service, "_fetch_sina_kline", lambda symbol: kline)
    monkeypatch.setattr(service, "_fetch_sina_minline", lambda symbol: sina)
    monkeypatch.setattr(service, "_fetch_tencent_minute", lambda symbol: tencent)
    monkeypatch.setattr(service, "list_daily_quotes", lambda ts_code, limit=5: [])
    monkeypatch.setattr(service, "fetch_realtime_quote", lambda ts_code: {})


@pytest.mark.parametrize("process_tz", ["UTC", "Pacific/Honolulu", "Asia/Tokyo"])
def test_candidate_date_boundary_uses_shanghai_business_day_not_process_timezone(
    monkeypatch: pytest.MonkeyPatch,
    process_tz: str,
) -> None:
    original_tz = os.environ.get("TZ")
    monkeypatch.setenv("TZ", process_tz)
    time.tzset()
    try:
        fixed_utc = datetime(2026, 7, 18, 16, 30, tzinfo=UTC)

        assert service._valid_candidate_date(date(2026, 7, 19), now=fixed_utc) is True
        assert service._valid_candidate_date(date(2026, 7, 20), now=fixed_utc) is False
    finally:
        if original_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original_tz
        time.tzset()


def test_fetched_at_projects_fixed_utc_to_naive_shanghai_wall_clock() -> None:
    fixed_utc = datetime(2026, 7, 18, 16, 30, tzinfo=UTC)

    assert service._shanghai_wall_clock_iso(now=fixed_utc) == "2026-07-19T00:30:00"


def test_complete_response_fetched_at_is_identical_across_process_timezones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_utc = datetime(2026, 7, 18, 16, 30, tzinfo=UTC)
    real_datetime = datetime

    class FrozenDateTime(real_datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return fixed_utc if tz is None else fixed_utc.astimezone(tz)

    _install_sources(
        monkeypatch,
        kline=[_kline_row("2026-07-17", 17.0)],
        sina=([], None),
        tencent=([], None),
    )
    monkeypatch.setattr(service, "datetime", FrozenDateTime)
    original_tz = os.environ.get("TZ")
    fetched_values: list[str] = []
    try:
        for process_tz in (original_tz, "UTC", "Pacific/Honolulu", "Asia/Tokyo"):
            if process_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = process_tz
            time.tzset()
            result = service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")
            fetched_values.append(result["fetched_at"])
    finally:
        if original_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original_tz
        time.tzset()

    assert fetched_values == ["2026-07-19T00:30:00"] * 4


def test_newer_tencent_date_anchors_today_and_recomputes_previous_from_kline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    undated_sina = [_point(17.5)]
    tencent = [_point(17.0, amount=1700.0)]
    _install_sources(
        monkeypatch,
        kline=[
            _kline_row("2026-07-15", 15.0),
            _kline_row("2026-07-16", 16.0),
        ],
        sina=(undated_sina, None),
        tencent=(tencent, date(2026, 7, 17)),
    )
    prev_close_call: dict[str, Any] = {}

    def resolve_prev_close(
        ts_code: str,
        *,
        trade_date: date | None,
        previous_points: list[dict[str, Any]],
    ) -> float:
        prev_close_call.update(
            ts_code=ts_code,
            trade_date=trade_date,
            previous_points=previous_points,
        )
        return 16.0

    monkeypatch.setattr(service, "_resolve_prev_close", resolve_prev_close)

    result = service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")

    assert result["trade_date"] == "2026-07-17"
    assert result["today_points"] == tencent
    assert result["prev_trade_date"] == "2026-07-16"
    assert result["previous_points"][0]["price"] == 16.0
    assert prev_close_call["trade_date"] == date(2026, 7, 17)
    assert prev_close_call["previous_points"] == result["previous_points"]
    assert "sina_minline_undated_discarded:no_response_date" in result["source"]["notes"]
    assert "today_points_from_tencent_minute" in result["source"]["notes"]


def test_tencent_beats_kline_on_same_date(monkeypatch: pytest.MonkeyPatch) -> None:
    tencent = [_point(17.2)]
    _install_sources(
        monkeypatch,
        kline=[_kline_row("2026-07-16", 16.0), _kline_row("2026-07-17", 17.0)],
        sina=([], None),
        tencent=(tencent, date(2026, 7, 17)),
    )

    result = service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")

    assert result["trade_date"] == "2026-07-17"
    assert result["today_points"] == tencent
    assert result["prev_trade_date"] == "2026-07-16"
    assert "today_points_from_tencent_minute" in result["source"]["notes"]


def test_undated_sina_is_discarded_when_tencent_fails_and_latest_kline_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    undated_sina = [_point(99.0)]
    monkeypatch.setattr(
        service,
        "_fetch_sina_kline",
        lambda symbol: [_kline_row("2026-07-15", 15.0), _kline_row("2026-07-16", 16.0)],
    )
    monkeypatch.setattr(service, "_fetch_sina_minline", lambda symbol: (undated_sina, None))
    monkeypatch.setattr(
        service,
        "_fetch_tencent_minute",
        lambda symbol: (_ for _ in ()).throw(RuntimeError("tencent unavailable")),
    )
    monkeypatch.setattr(service, "list_daily_quotes", lambda ts_code, limit=5: [])
    monkeypatch.setattr(service, "fetch_realtime_quote", lambda ts_code: {})

    result = service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")

    assert result["trade_date"] == "2026-07-16"
    assert result["today_points"] != undated_sina
    assert result["today_points"][0]["price"] == 16.0
    assert result["prev_trade_date"] == "2026-07-15"
    assert "today_points_from_sina_kline" in result["source"]["notes"]
    assert any(note.startswith("tencent_minute_failed:") for note in result["source"]["notes"])


def test_dated_sina_beats_tencent_and_kline_on_latest_same_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sina = [_point(17.3)]
    _install_sources(
        monkeypatch,
        kline=[_kline_row("2026-07-16", 16.0), _kline_row("2026-07-17", 17.0)],
        sina=(sina, date(2026, 7, 17)),
        tencent=([_point(17.2)], date(2026, 7, 17)),
    )

    result = service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")

    assert result["trade_date"] == "2026-07-17"
    assert result["today_points"] == sina
    assert result["prev_trade_date"] == "2026-07-16"
    assert "today_points_from_sina_minline" in result["source"]["notes"]


def test_only_one_kline_date_has_no_previous_points(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_sources(
        monkeypatch,
        kline=[_kline_row("2026-07-17", 17.0)],
        sina=([_point(88.0)], None),
        tencent=([], None),
    )

    result = service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")

    assert result["trade_date"] == "2026-07-17"
    assert result["prev_trade_date"] is None
    assert result["previous_points"] == []
    assert result["today_points"][0]["price"] == 17.0


def test_future_dated_candidate_cannot_override_latest_legal_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    future = date.max
    _install_sources(
        monkeypatch,
        kline=[_kline_row("2026-07-17", 17.0)],
        sina=([_point(99.0)], future),
        tencent=([_point(17.2)], date(2026, 7, 17)),
    )

    result = service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")

    assert result["trade_date"] == "2026-07-17"
    assert result["today_points"][0]["price"] == 17.2
    assert f"sina_minline_invalid_date_discarded:{future.isoformat()}" in result["source"]["notes"]


def test_cache_miss_fetches_each_minute_source_once_without_date_or_point_loops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"kline": 0, "sina": 0, "tencent": 0}

    def kline(symbol: str) -> list[dict[str, Any]]:
        calls["kline"] += 1
        return [_kline_row("2026-07-17", 17.0)]

    def sina(symbol: str) -> tuple[list[dict[str, Any]], date | None]:
        calls["sina"] += 1
        return [_point(17.1)], None

    def tencent(symbol: str) -> tuple[list[dict[str, Any]], date | None]:
        calls["tencent"] += 1
        return [_point(17.2)], date(2026, 7, 17)

    monkeypatch.setattr(service, "_fetch_sina_kline", kline)
    monkeypatch.setattr(service, "_fetch_sina_minline", sina)
    monkeypatch.setattr(service, "_fetch_tencent_minute", tencent)
    monkeypatch.setattr(service, "_resolve_prev_close", lambda *args, **kwargs: None)

    service._fetch_intraday_quote_uncached("000001.SZ", "sz000001")

    assert calls == {"kline": 1, "sina": 1, "tencent": 1}


def test_sina_minline_parser_keeps_undated_points_undated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        service,
        "_http_get_text",
        lambda url: json.dumps(
            {
                "result": {
                    "data": [
                        {"m": "0930", "p": "17.01", "avg_p": "17.00", "v": "100"},
                    ]
                }
            }
        ),
    )

    points, source_date = service._fetch_sina_minline("sz000001")

    assert source_date is None
    assert points == [
        {
            "time": "09:30:00",
            "price": 17.01,
            "avg_price": 17.0,
            "volume": 100,
            "amount": None,
        }
    ]
    assert "date" not in points[0]


@pytest.mark.parametrize(
    "payload",
    [
        {
            "result": {
                "date": "2026-07-17",
                "data": [{"m": "0930", "p": "17.01", "avg_p": "17.00", "v": "100"}],
            }
        },
        {
            "result": {
                "data": [
                    {
                        "m": "2026-07-17 09:30:00",
                        "p": "17.01",
                        "avg_p": "17.00",
                        "v": "100",
                    }
                ]
            }
        },
    ],
)
def test_sina_minline_parser_accepts_only_response_owned_dates(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, Any],
) -> None:
    monkeypatch.setattr(service, "_http_get_text", lambda url: json.dumps(payload))

    points, source_date = service._fetch_sina_minline("sz000001")

    assert source_date == date(2026, 7, 17)
    assert points[0]["time"] == "09:30:00"
    assert "date" not in points[0]
