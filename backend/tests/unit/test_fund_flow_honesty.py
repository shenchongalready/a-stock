from __future__ import annotations

from datetime import date, timedelta

from src.services.event import signal_event_service
from src.services.market import fund_flow_unified_service as service
from src.services.ops import historical_research_service


def _point(day: str, main_net, *, provider: str = "tushare", source_quality: str = "primary"):
    return {
        "ts_code": "000001.SZ",
        "time": day,
        "trade_time": day,
        "trade_date": day,
        "provider": provider,
        "frequency": "daily",
        "main_net": main_net,
        "net_mf_amount": main_net,
        "source_quality": source_quality,
        "raw": {},
    }


class _TushareClient:
    def __init__(self, rows=None, error: Exception | None = None):
        self.rows = list(rows or [])
        self.error = error
        self.calls = 0

    def get_moneyflow(self, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.rows


def _install_history_fakes(
    monkeypatch,
    *,
    cached,
    calendar_rows=None,
    calendar_error: Exception | None = None,
    tushare_rows=None,
    tushare_error: Exception | None = None,
    eastmoney_rows=None,
    eastmoney_error: Exception | None = None,
):
    monkeypatch.setattr(service, "_cached_daily_points", lambda *args, **kwargs: list(cached))
    calendar_calls: list[tuple[str, dict]] = []

    def fake_fetch_all(sql, params):
        calendar_calls.append((sql, dict(params)))
        if calendar_error is not None:
            raise calendar_error
        return [{"cal_date": value} for value in (calendar_rows or [])]

    monkeypatch.setattr(service, "fetch_all", fake_fetch_all, raising=False)
    client = _TushareClient(tushare_rows, tushare_error)
    monkeypatch.setattr(service.config_service, "make_system_tushare_client", lambda: client)
    eastmoney_calls: list[dict] = []

    def fake_eastmoney(*args, **kwargs):
        eastmoney_calls.append(dict(kwargs))
        if eastmoney_error is not None:
            raise eastmoney_error
        return {"points": list(eastmoney_rows or [])}

    monkeypatch.setattr(service, "fetch_fund_flow", fake_eastmoney)
    persisted: list[tuple[list[dict], str, str]] = []

    def fake_persist(points, *, ts_code, provider):
        persisted.append((list(points), ts_code, provider))
        return len(points)

    monkeypatch.setattr(service, "_persist_daily_points", fake_persist)
    return client, eastmoney_calls, calendar_calls, persisted


def _dual_provider_cache_rows(count: int) -> tuple[list[date], list[dict]]:
    dates = [date(2026, 1, 1) + timedelta(days=index) for index in range(count)]
    rows: list[dict] = []
    for trade_date in reversed(dates):
        day = trade_date.isoformat()
        rows.extend(
            [
                _point(day, float(trade_date.day), provider="eastmoney", source_quality="fallback"),
                _point(day, float(trade_date.day + 100)),
            ]
        )
    return dates, rows


def test_all_four_main_components_missing_remain_null_and_summary_empty():
    point = service.normalize_tushare_moneyflow_row("000001.SZ", {"trade_date": "20260717"})

    assert point["main_net"] is None
    assert point["net_mf_amount"] is None
    assert point["small_net"] is None
    assert point["medium_net"] is None
    assert point["big_net"] is None
    assert point["super_big_net"] is None
    assert point["source_quality"] == "partial"
    summary = service._summary([point])
    assert summary["count"] == 0
    assert summary["main_net_avg"] is None
    assert summary["positive_rate"] is None
    assert summary["latest"] is None
    assert summary["top_inflow"] == [] and summary["top_outflow"] == []


def test_complete_four_components_derive_missing_main_net_in_cny():
    point = service.normalize_tushare_moneyflow_row(
        "000001.SZ",
        {
            "trade_date": "20260717",
            "buy_lg_amount": 100,
            "sell_lg_amount": 40,
            "buy_elg_amount": 30,
            "sell_elg_amount": 10,
            "net_mf_amount": None,
        },
    )

    assert point["main_net"] == 800_000
    assert point["net_mf_amount"] == 800_000
    assert point["big_net"] == 600_000
    assert point["super_big_net"] == 200_000
    assert point["source_quality"] == "primary"


def test_eastmoney_main_net_does_not_backfill_missing_net_mf_amount():
    point = service.normalize_eastmoney_point(
        "000001.SZ",
        {"time": "2026-07-17", "main_net": 123.0},
        frequency="daily",
    )

    assert point["main_net"] == 123.0
    assert point["net_mf_amount"] is None


def test_single_missing_side_keeps_affected_net_and_main_null():
    point = service.normalize_tushare_moneyflow_row(
        "000001.SZ",
        {
            "trade_date": "20260717",
            "buy_sm_amount": 0,
            "sell_sm_amount": 0,
            "buy_lg_amount": 100,
            "sell_lg_amount": None,
            "buy_elg_amount": 30,
            "sell_elg_amount": 10,
        },
    )

    assert point["small_net"] == 0
    assert point["big_net"] is None
    assert point["super_big_net"] == 200_000
    assert point["main_net"] is None
    assert point["net_mf_amount"] is None
    assert point["source_quality"] == "partial"


def test_legal_zero_is_valid_summary_sample_but_neither_positive_nor_negative():
    point = service.normalize_tushare_moneyflow_row(
        "000001.SZ",
        {
            "trade_date": "20260717",
            "buy_lg_amount": 0,
            "sell_lg_amount": 0,
            "buy_elg_amount": 0,
            "sell_elg_amount": 0,
            "net_mf_amount": 0,
        },
    )

    summary = service._summary([point])
    assert point["main_net"] == 0 and point["net_mf_amount"] == 0
    assert point["source_quality"] == "primary"
    assert summary["count"] == 1
    assert summary["main_net_avg"] == 0
    assert summary["positive"] == 0 and summary["negative"] == 0
    assert summary["positive_rate"] == 0
    assert summary["latest"] is point


def test_two_day_window_with_one_cached_day_fetches_and_merges_new_first(monkeypatch):
    client, eastmoney_calls, calendar_calls, persisted = _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-16", 10.0)],
        calendar_rows=[date(2026, 7, 17), date(2026, 7, 16)],
        tushare_rows=[
            {
                "trade_date": "20260716",
                "buy_lg_amount": 2,
                "sell_lg_amount": 1,
                "buy_elg_amount": 1,
                "sell_elg_amount": 0,
                "net_mf_amount": 2,
            },
            {
                "trade_date": "20260717",
                "buy_lg_amount": 3,
                "sell_lg_amount": 1,
                "buy_elg_amount": 2,
                "sell_elg_amount": 1,
                "net_mf_amount": 3,
            },
        ],
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ", start_date=date(2026, 7, 16), end_date=date(2026, 7, 17), limit=2
    )

    assert client.calls == 1 and eastmoney_calls == []
    assert len(calendar_calls) == 1
    assert [point["trade_date"] for point in result["points"]] == ["2026-07-16", "2026-07-17"]
    assert result["points"][0]["main_net"] == 20_000
    assert result["cached"] is False
    assert result["source_quality"] == "primary"
    assert result["timescale_synced"] == 2
    assert len(persisted) == 1


def test_complete_two_day_cache_uses_one_calendar_query_and_zero_upstream(monkeypatch):
    client, eastmoney_calls, calendar_calls, persisted = _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-16", 10.0), _point("2026-07-17", 20.0)],
        calendar_rows=[date(2026, 7, 17), date(2026, 7, 16)],
        tushare_error=AssertionError("complete cache must not call Tushare"),
        eastmoney_error=AssertionError("complete cache must not call Eastmoney"),
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ", start_date=date(2026, 7, 16), end_date=date(2026, 7, 17), limit=2
    )

    assert result["cached"] is True
    assert result["summary"]["count"] == 2
    assert client.calls == 0 and eastmoney_calls == [] and persisted == []
    assert len(calendar_calls) == 1


def test_cached_same_day_provider_selection_is_order_independent(monkeypatch):
    eastmoney = _point("2026-07-17", 10.0, provider="eastmoney", source_quality="fallback")
    tushare = _point("2026-07-17", 20.0)
    seen: list[list[dict]] = []

    for rows in ([eastmoney, tushare], [tushare, eastmoney]):
        monkeypatch.setattr(
            service._TIMESCALE_STORE,
            "list_stock_fund_flows",
            lambda **_kwargs: list(rows),
        )
        seen.append(
            service._cached_daily_points(
                "000001.SZ",
                start_date=date(2026, 7, 17),
                end_date=date(2026, 7, 17),
                limit=1,
            )
        )

    assert seen[0] == seen[1]
    assert seen[0][0]["provider"] == "tushare"
    assert seen[0][0]["main_net"] == 20.0


def test_cached_valid_eastmoney_wins_over_missing_tushare(monkeypatch):
    rows = [
        _point("2026-07-17", None, provider="tushare", source_quality="partial"),
        _point("2026-07-17", 10.0, provider="eastmoney", source_quality="fallback"),
    ]
    monkeypatch.setattr(service._TIMESCALE_STORE, "list_stock_fund_flows", lambda **_kwargs: rows)

    points = service._cached_daily_points(
        "000001.SZ",
        start_date=date(2026, 7, 17),
        end_date=date(2026, 7, 17),
        limit=1,
    )

    assert len(points) == 1
    assert points[0]["provider"] == "eastmoney"
    assert points[0]["main_net"] == 10.0


def test_dual_provider_complete_cache_reads_two_rows_per_day_before_business_limit(monkeypatch):
    rows = [
        _point("2026-07-17", 17.0, provider="eastmoney", source_quality="fallback"),
        _point("2026-07-17", 117.0),
        _point("2026-07-16", 16.0, provider="eastmoney", source_quality="fallback"),
        _point("2026-07-16", 116.0),
    ]
    cache_calls: list[dict] = []

    def fake_list_stock_fund_flows(**kwargs):
        cache_calls.append(dict(kwargs))
        return rows[: kwargs["limit"]]

    monkeypatch.setattr(service._TIMESCALE_STORE, "list_stock_fund_flows", fake_list_stock_fund_flows)
    calendar_calls: list[dict] = []

    def fake_fetch_all(_sql, params):
        calendar_calls.append(dict(params))
        return [{"cal_date": date(2026, 7, 17)}, {"cal_date": date(2026, 7, 16)}]

    monkeypatch.setattr(service, "fetch_all", fake_fetch_all)
    client = _TushareClient(error=AssertionError("complete cache must not call Tushare"))
    monkeypatch.setattr(service.config_service, "make_system_tushare_client", lambda: client)
    eastmoney_calls: list[dict] = []
    monkeypatch.setattr(service, "fetch_fund_flow", lambda *args, **kwargs: eastmoney_calls.append(kwargs))

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ",
        start_date=date(2026, 7, 16),
        end_date=date(2026, 7, 17),
        limit=2,
    )

    assert len(cache_calls) == 1 and cache_calls[0]["limit"] == 4
    assert len(calendar_calls) == 1
    assert client.calls == 0 and eastmoney_calls == []
    assert [point["trade_date"] for point in result["points"]] == ["2026-07-16", "2026-07-17"]
    assert [point["provider"] for point in result["points"]] == ["tushare", "tushare"]


def test_bounded_limit_zero_reads_all_eighty_dual_provider_cache_days(monkeypatch):
    expected_dates, rows = _dual_provider_cache_rows(80)
    cache_limits: list[int] = []

    def fake_list_stock_fund_flows(**kwargs):
        cache_limits.append(int(kwargs["limit"]))
        return rows[: kwargs["limit"]]

    monkeypatch.setattr(service._TIMESCALE_STORE, "list_stock_fund_flows", fake_list_stock_fund_flows)
    calendar_calls: list[dict] = []

    def fake_fetch_all(_sql, params):
        calendar_calls.append(dict(params))
        return [{"cal_date": value} for value in reversed(expected_dates)]

    monkeypatch.setattr(service, "fetch_all", fake_fetch_all)
    client = _TushareClient(error=AssertionError("complete cache must not call Tushare"))
    monkeypatch.setattr(service.config_service, "make_system_tushare_client", lambda: client)
    eastmoney_calls: list[dict] = []
    monkeypatch.setattr(service, "fetch_fund_flow", lambda *args, **kwargs: eastmoney_calls.append(kwargs))

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ",
        start_date=expected_dates[0],
        end_date=expected_dates[-1],
        limit=0,
    )

    assert cache_limits == [160] and len(calendar_calls) == 1
    assert client.calls == 0 and eastmoney_calls == []
    assert len(result["points"]) == 80
    assert {point["trade_date"] for point in result["points"]} == {
        value.isoformat() for value in expected_dates
    }
    assert result["cached"] is True and result["source_quality"] == "primary"


def test_force_refresh_failure_returns_all_eighty_bounded_cache_days_as_partial(monkeypatch):
    expected_dates, rows = _dual_provider_cache_rows(80)
    cache_limits: list[int] = []
    calendar_calls: list[dict] = []

    def fake_list_stock_fund_flows(**kwargs):
        cache_limits.append(int(kwargs["limit"]))
        return rows[: kwargs["limit"]]

    monkeypatch.setattr(service._TIMESCALE_STORE, "list_stock_fund_flows", fake_list_stock_fund_flows)

    def fake_fetch_all(_sql, params):
        calendar_calls.append(dict(params))
        return [{"cal_date": value} for value in reversed(expected_dates)]

    monkeypatch.setattr(service, "fetch_all", fake_fetch_all)
    client = _TushareClient(error=RuntimeError("refresh failed"))
    monkeypatch.setattr(service.config_service, "make_system_tushare_client", lambda: client)
    eastmoney_calls: list[dict] = []

    def failed_eastmoney(*_args, **kwargs):
        eastmoney_calls.append(dict(kwargs))
        raise RuntimeError("refresh fallback failed")

    monkeypatch.setattr(service, "fetch_fund_flow", failed_eastmoney)

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ",
        start_date=expected_dates[0],
        end_date=expected_dates[-1],
        limit=0,
        force_refresh=True,
    )

    assert cache_limits == [160] and len(calendar_calls) == 1
    assert client.calls == 1 and len(eastmoney_calls) == 1
    assert len(result["points"]) == 80
    assert {point["trade_date"] for point in result["points"]} == {
        value.isoformat() for value in expected_dates
    }
    assert result["cached"] is True and result["source_quality"] == "partial"
    assert {error["provider"] for error in result["errors"]} >= {"tushare", "eastmoney", "coverage"}


def test_unbounded_limit_zero_keeps_unknown_coverage_and_sixty_day_cache_cap(monkeypatch):
    _expected_dates, rows = _dual_provider_cache_rows(80)
    cache_limits: list[int] = []

    def fake_list_stock_fund_flows(**kwargs):
        cache_limits.append(int(kwargs["limit"]))
        return rows[: kwargs["limit"]]

    monkeypatch.setattr(service._TIMESCALE_STORE, "list_stock_fund_flows", fake_list_stock_fund_flows)

    def unexpected_calendar(*_args, **_kwargs):
        raise AssertionError("unbounded mode must not query calendar")

    monkeypatch.setattr(service, "fetch_all", unexpected_calendar)
    client = _TushareClient(error=RuntimeError("refresh failed"))
    monkeypatch.setattr(service.config_service, "make_system_tushare_client", lambda: client)

    def failed_eastmoney(*_args, **_kwargs):
        raise RuntimeError("refresh fallback failed")

    monkeypatch.setattr(service, "fetch_fund_flow", failed_eastmoney)

    result = service.fetch_historical_daily_fund_flow("000001.SZ", limit=0)

    assert cache_limits == [120]
    assert len(result["points"]) == 60
    assert result["cached"] is True and result["source_quality"] == "partial"
    assert any(error["provider"] == "coverage" for error in result["errors"])


def test_tushare_partial_then_eastmoney_fills_group_without_missing_overwrite(monkeypatch):
    client, eastmoney_calls, _, _ = _install_history_fakes(
        monkeypatch,
        cached=[],
        calendar_rows=[date(2026, 7, 17), date(2026, 7, 16)],
        tushare_rows=[
            {
                "trade_date": "20260716",
                "buy_lg_amount": 2,
                "sell_lg_amount": 1,
                "buy_elg_amount": 1,
                "sell_elg_amount": 0,
                "net_mf_amount": 2,
            },
            {"trade_date": "20260717"},
        ],
        eastmoney_rows=[{"time": "2026-07-17", "main_net": 30_000.0}],
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ", start_date=date(2026, 7, 16), end_date=date(2026, 7, 17), limit=2
    )

    assert client.calls == 1 and len(eastmoney_calls) == 1
    assert [point["main_net"] for point in result["points"]] == [20_000, 30_000]
    assert result["fallback_used"] is True
    assert result["source_quality"] == "fallback"
    assert result["errors"] == []


def test_upstream_failures_return_partial_cached_points_with_errors(monkeypatch):
    _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-16", 10.0)],
        calendar_rows=[date(2026, 7, 17), date(2026, 7, 16)],
        tushare_error=RuntimeError("tushare down"),
        eastmoney_error=RuntimeError("eastmoney down"),
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ", start_date=date(2026, 7, 16), end_date=date(2026, 7, 17), limit=2
    )

    assert result["cached"] is True
    assert result["source_quality"] == "partial"
    assert [point["trade_date"] for point in result["points"]] == ["2026-07-16"]
    assert result["errors"]
    assert {error["provider"] for error in result["errors"]} >= {"tushare", "eastmoney", "coverage"}


def test_limit_one_requires_only_latest_open_day(monkeypatch):
    client, _, calendar_calls, _ = _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-17", 20.0)],
        calendar_rows=[date(2026, 7, 17)],
        tushare_error=AssertionError("latest cached day is complete"),
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ", start_date=date(2026, 7, 1), end_date=date(2026, 7, 17), limit=1
    )

    assert result["cached"] is True and client.calls == 0
    sql, params = calendar_calls[0]
    assert "ORDER BY cal_date DESC" in sql and "LIMIT :limit" in sql
    assert params["limit"] == 1


def test_calendar_query_failure_never_marks_cache_complete(monkeypatch):
    client, eastmoney_calls, _, _ = _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-16", 10.0), _point("2026-07-17", 20.0)],
        calendar_error=RuntimeError("calendar unavailable"),
        tushare_rows=[],
        eastmoney_rows=[],
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ", start_date=date(2026, 7, 16), end_date=date(2026, 7, 17), limit=2
    )

    assert client.calls == 1 and len(eastmoney_calls) == 1
    assert result["cached"] is True
    assert result["source_quality"] == "partial"
    assert any(error["provider"] == "trade_calendar" for error in result["errors"])


def test_calendar_success_with_no_open_days_is_true_empty_window(monkeypatch):
    client, eastmoney_calls, calendar_calls, _ = _install_history_fakes(
        monkeypatch,
        cached=[],
        calendar_rows=[],
        tushare_error=AssertionError("empty market window must not fetch"),
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ", start_date=date(2026, 7, 18), end_date=date(2026, 7, 19), limit=2
    )

    assert result["cached"] is True
    assert result["points"] == [] and result["summary"]["count"] == 0
    assert client.calls == 0 and eastmoney_calls == [] and len(calendar_calls) == 1


def test_unbounded_limit_requires_same_count_of_distinct_valid_dates(monkeypatch):
    client, _, calendar_calls, _ = _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-16", 10.0), _point("2026-07-17", None, source_quality="partial")],
        tushare_rows=[
            {
                "trade_date": "20260717",
                "buy_lg_amount": 1,
                "sell_lg_amount": 0,
                "buy_elg_amount": 0,
                "sell_elg_amount": 0,
                "net_mf_amount": 1,
            }
        ],
    )

    result = service.fetch_historical_daily_fund_flow("000001.SZ", limit=2)

    assert calendar_calls == []
    assert client.calls == 1
    assert result["summary"]["count"] == 2


def test_force_refresh_does_not_use_complete_cache_as_success_shortcut(monkeypatch):
    client, eastmoney_calls, _, _ = _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-16", 10.0), _point("2026-07-17", 20.0)],
        calendar_rows=[date(2026, 7, 17), date(2026, 7, 16)],
        tushare_error=RuntimeError("refresh failed"),
        eastmoney_error=RuntimeError("refresh fallback failed"),
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ",
        start_date=date(2026, 7, 16),
        end_date=date(2026, 7, 17),
        limit=2,
        force_refresh=True,
    )

    assert client.calls == 1 and len(eastmoney_calls) == 1
    assert result["cached"] is True
    assert result["source_quality"] == "partial"
    assert result["errors"]


def test_force_refresh_missing_fresh_value_is_not_masked_by_valid_cache(monkeypatch):
    _install_history_fakes(
        monkeypatch,
        cached=[_point("2026-07-16", 10.0), _point("2026-07-17", 20.0)],
        calendar_rows=[date(2026, 7, 17), date(2026, 7, 16)],
        tushare_rows=[
            {
                "trade_date": "20260716",
                "buy_lg_amount": 2,
                "sell_lg_amount": 1,
                "buy_elg_amount": 1,
                "sell_elg_amount": 0,
                "net_mf_amount": 2,
            },
            {"trade_date": "20260717"},
        ],
        eastmoney_error=RuntimeError("fallback failed"),
    )

    result = service.fetch_historical_daily_fund_flow(
        "000001.SZ",
        start_date=date(2026, 7, 16),
        end_date=date(2026, 7, 17),
        limit=2,
        force_refresh=True,
    )

    assert [point["main_net"] for point in result["points"]] == [20_000, None]
    assert result["cached"] is True
    assert result["source_quality"] == "partial"
    assert result["errors"]


def test_missing_stock_fund_flow_generates_no_event_or_historical_signal(monkeypatch):
    monkeypatch.setattr(
        signal_event_service,
        "fetch_realtime_fund_flow",
        lambda *args, **kwargs: {"latest": {"main_net": None}, "main_net_sum": None},
    )
    monkeypatch.setattr(historical_research_service, "_stock_name", lambda _ts_code: None)
    missing_point = _point("2026-07-17", None, source_quality="partial")

    assert signal_event_service._stock_fund_flow_signal_item("000001.SZ") is None
    assert historical_research_service._standard_daily_fund_flow_items(
        "000001.SZ",
        {"provider": "tushare", "frequency": "daily", "source_quality": "partial", "points": [missing_point]},
        limit_per_symbol=1,
    ) == []


def test_true_zero_stock_fund_flow_is_not_overwritten_by_fallback(monkeypatch):
    monkeypatch.setattr(
        signal_event_service,
        "fetch_realtime_fund_flow",
        lambda *args, **kwargs: {
            "provider": "eastmoney",
            "frequency": "realtime_minute",
            "name": "零流量样本",
            "latest": {"main_net": 0, "time": "14:30"},
            "main_net_sum": 99_000_000,
        },
    )

    item = signal_event_service._stock_fund_flow_signal_item("000001.SZ")

    assert item is not None
    assert "0.00" in item.title
    assert "9900" not in item.title
