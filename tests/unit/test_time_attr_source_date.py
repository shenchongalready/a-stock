from __future__ import annotations

from datetime import datetime as real_datetime

from src.services.event import signal_event_service as service
from src.services.news.store import _content_hash, _url_hash


class _FrozenDateTime(real_datetime):
    current = real_datetime(2026, 7, 19, 12, 0, 0)

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls.current
        return cls.current.replace(tzinfo=tz)


def _capital_snapshot(
    *,
    margin: dict | None = None,
    margin_change: float | None = None,
    holder: dict | None = None,
    dividends: list[dict] | None = None,
    unlock_summary: dict | None = None,
    block_summary: dict | None = None,
) -> dict:
    return {
        "margin_trading": {"latest": margin or {}, "latest_balance_change_pct": margin_change},
        "holder_num": {"latest": holder or {}},
        "dividend_history": {
            "items": list(dividends or []),
            "summary": {
                "cash_dividend_count": len(dividends or []),
                "latest_cash_dividend": (dividends or [{}])[0].get("cash_dividend"),
            },
        },
        "unlock_warnings": {"summary": unlock_summary or {}},
        "block_trades": {"summary": block_summary or {}},
    }


def test_margin_and_holder_use_source_dates_not_frozen_execution_day(monkeypatch):
    _FrozenDateTime.current = real_datetime(2026, 7, 19, 12)
    monkeypatch.setattr(service, "datetime", _FrozenDateTime)
    monkeypatch.setattr(
        service,
        "fetch_capital_layer_snapshot",
        lambda _ts_code: _capital_snapshot(
            margin={"trade_date": "2026-07-16", "rzrqye": 1_000_000, "rzmre": 100_000, "rqye": 10_000},
            margin_change=8.0,
            holder={"end_date": "2026-06-30", "holder_num": 1000, "holder_num_change_pct": -8.0},
        ),
    )

    items = service._capital_layer_signal_items("000001.SZ")

    assert [item.title[:10] for item in items] == ["2026-07-16", "2026-06-30"]
    assert [item.published_at for item in items] == [
        real_datetime(2026, 7, 16),
        real_datetime(2026, 6, 30),
    ]
    assert all(not item.title.startswith("2026-07-19") for item in items)


def test_dividend_prefers_ex_date_then_report_date_and_skips_missing_dates(monkeypatch):
    cases = [
        (
            [{"cash_dividend": 0.5, "ex_dividend_date": "2026-07-10", "report_date": "2026-06-30"}],
            "2026-07-10",
        ),
        ([{"cash_dividend": 0.5, "ex_dividend_date": None, "report_date": "2026-06-30"}], "2026-06-30"),
        ([{"cash_dividend": 0.5, "ex_dividend_date": None, "report_date": None}], None),
    ]

    for dividends, expected_date in cases:
        monkeypatch.setattr(
            service,
            "fetch_capital_layer_snapshot",
            lambda _ts_code, rows=dividends: _capital_snapshot(dividends=rows),
        )
        items = service._capital_layer_signal_items("000001.SZ")
        if expected_date is None:
            assert items == []
        else:
            assert len(items) == 1
            assert items[0].title.startswith(expected_date)
            assert items[0].published_at == real_datetime.fromisoformat(expected_date)


def test_industry_quality_gate_and_fetched_at_source_date(monkeypatch):
    row = {"name": "银行", "main_net_amt": 100_000_000, "main_net_pct": 1.2}

    for source_quality in ("stale_cache", "unavailable"):
        monkeypatch.setattr(
            service,
            "fetch_industry_fund_flow",
            lambda **_kwargs: {
                "source_quality": source_quality,
                "fetched_at": "2026-07-18T14:30:00",
                "items": [row],
            },
        )
        assert service._industry_fund_flow_signal_items(limit=1) == []

    for source_quality in ("live", "degraded_semantics"):
        monkeypatch.setattr(
            service,
            "fetch_industry_fund_flow",
            lambda quality=source_quality, **_kwargs: {
                "source_quality": quality,
                "fetched_at": "2026-07-18T14:30:00",
                "items": [row],
            },
        )
        items = service._industry_fund_flow_signal_items(limit=1)
        assert len(items) == 1
        assert items[0].title.startswith("2026-07-18")
        assert items[0].published_at == real_datetime(2026, 7, 18, 14, 30)

    for fetched_at in (None, "not-a-date"):
        monkeypatch.setattr(
            service,
            "fetch_industry_fund_flow",
            lambda value=fetched_at, **_kwargs: {
                "source_quality": "live",
                "fetched_at": value,
                "items": [row],
            },
        )
        assert service._industry_fund_flow_signal_items(limit=1) == []


def test_bad_source_date_skips_only_that_item(monkeypatch):
    monkeypatch.setattr(
        service,
        "fetch_capital_layer_snapshot",
        lambda _ts_code: _capital_snapshot(
            margin={"trade_date": "not-a-date", "rzrqye": 1_000_000},
            margin_change=8.0,
            holder={"end_date": "2026-06-30", "holder_num": 1000, "holder_num_change_pct": 8.0},
            dividends=[
                {"cash_dividend": 0.5, "ex_dividend_date": "bad-date", "report_date": "2026-06-01"},
                {"cash_dividend": 0.4, "ex_dividend_date": None, "report_date": "2026-05-31"},
            ],
        ),
    )

    items = service._capital_layer_signal_items("000001.SZ")

    assert len(items) == 2
    assert [item.title[:10] for item in items] == ["2026-06-30", "2026-05-31"]
    assert all("融资融券" not in item.title for item in items)


def test_same_snapshot_is_identical_across_execution_days(monkeypatch):
    capital_snapshot = _capital_snapshot(
        margin={"trade_date": "2026-07-16", "rzrqye": 1_000_000},
        margin_change=8.0,
        holder={"end_date": "2026-06-30", "holder_num": 1000, "holder_num_change_pct": -8.0},
        dividends=[{"cash_dividend": 0.5, "ex_dividend_date": "2026-07-10"}],
    )
    industry_snapshot = {
        "source_quality": "live",
        "fetched_at": "2026-07-18T14:30:00",
        "items": [{"name": "银行", "main_net_amt": 100_000_000, "main_net_pct": 1.2}],
    }
    monkeypatch.setattr(service, "datetime", _FrozenDateTime)
    monkeypatch.setattr(service, "fetch_capital_layer_snapshot", lambda _ts_code: capital_snapshot)
    monkeypatch.setattr(service, "fetch_industry_fund_flow", lambda **_kwargs: industry_snapshot)

    _FrozenDateTime.current = real_datetime(2026, 7, 19, 12)
    first = service._capital_layer_signal_items("000001.SZ") + service._industry_fund_flow_signal_items(limit=1)
    _FrozenDateTime.current = real_datetime(2026, 7, 20, 12)
    second = service._capital_layer_signal_items("000001.SZ") + service._industry_fund_flow_signal_items(limit=1)

    assert first == second
    assert [(item.title, item.published_at) for item in first] == [
        (item.title, item.published_at) for item in second
    ]
    assert [(_url_hash(item.url, item.title), _content_hash(item)) for item in first] == [
        (_url_hash(item.url, item.title), _content_hash(item)) for item in second
    ]


def test_dragon_tiger_and_out_of_scope_sources_keep_existing_dates(monkeypatch):
    _FrozenDateTime.current = real_datetime(2026, 7, 19, 12)
    monkeypatch.setattr(service, "datetime", _FrozenDateTime)
    monkeypatch.setattr(
        service,
        "fetch_dragon_tiger",
        lambda **_kwargs: {
            "items": [{"ts_code": "000001.SZ", "name": "平安银行", "trade_date": "2026-07-16", "net_buy_amt": 1_000_000}]
        },
    )
    monkeypatch.setattr(
        service,
        "fetch_hot_stocks",
        lambda **_kwargs: [{"ts_code": "000001.SZ", "name": "平安银行", "pct_chg": 1.0, "order": 1}],
    )
    monkeypatch.setattr(
        service,
        "fetch_realtime_fund_flow",
        lambda *_args, **_kwargs: {"name": "平安银行", "latest": {"main_net": 1_000_000, "time": "14:30"}},
    )
    monkeypatch.setattr(
        service,
        "fetch_capital_layer_snapshot",
        lambda _ts_code: _capital_snapshot(
            unlock_summary={"upcoming_count": 1, "upcoming_market_cap": 1_000_000},
            block_summary={"count": 1, "amount_total": 1_000_000, "discount_count": 0},
        ),
    )

    dragon = service._dragon_tiger_signal_items(limit=1)
    hot = service._hot_signal_items(limit=1)
    stock_flow = service._stock_fund_flow_signal_item("000001.SZ")
    capital = service._capital_layer_signal_items("000001.SZ")

    assert dragon[0].title.startswith("2026-07-16")
    assert dragon[0].published_at == real_datetime(2026, 7, 16)
    assert hot[0].title.startswith("2026-07-19") and hot[0].published_at == _FrozenDateTime.current
    assert stock_flow is not None
    assert stock_flow.title.startswith("2026-07-19") and stock_flow.published_at == _FrozenDateTime.current
    assert len(capital) == 2
    assert all(item.title.startswith("2026-07-19") for item in capital)
    assert all(item.published_at == _FrozenDateTime.current for item in capital)
