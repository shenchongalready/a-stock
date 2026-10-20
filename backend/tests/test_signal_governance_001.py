from __future__ import annotations

from src.config import signal_thresholds as thresholds
from src.services.event import signal_event_service as service


def test_signal_threshold_defaults_match_governed_values() -> None:
    assert thresholds.DRAGON_TIGER_NET_BUY_HIGH == 50_000_000.0
    assert thresholds.DRAGON_TIGER_NET_BUY_MEDIUM == 10_000_000.0
    assert thresholds.INDUSTRY_FUND_FLOW_MAIN_NET_HIGH == 30_852_010_600.0
    assert thresholds.INDUSTRY_FUND_FLOW_MAIN_NET_MEDIUM == 3_233_777_800.0
    assert thresholds.STOCK_FUND_FLOW_MAIN_NET_HIGH == 100_000_000.0
    assert thresholds.STOCK_FUND_FLOW_MAIN_NET_MEDIUM == 20_000_000.0
    assert thresholds.HOT_PCT_CHANGE_HIGH == 7.0
    assert thresholds.HOT_PCT_CHANGE_MEDIUM == 3.0
    assert thresholds.MARGIN_BALANCE_CHANGE_EMIT_MIN == 1.0
    assert thresholds.MARGIN_BALANCE_CHANGE_HIGH == 8.0
    assert thresholds.MARGIN_BALANCE_CHANGE_MEDIUM == 3.0
    assert thresholds.HOLDER_COUNT_CHANGE_EMIT_MIN == 5.0
    assert thresholds.HOLDER_COUNT_CHANGE_HIGH == 20.0
    assert thresholds.HOLDER_COUNT_CHANGE_MEDIUM == 8.0
    assert thresholds.UNLOCK_MARKET_CAP_HIGH == 1_000_000_000.0
    assert thresholds.BLOCK_TRADE_AMOUNT_HIGH == 300_000_000.0
    assert thresholds.BLOCK_TRADE_AMOUNT_MEDIUM == 50_000_000.0


def test_hot_signal_impact_level_golden(monkeypatch) -> None:
    monkeypatch.setattr(
        service,
        "fetch_hot_stocks",
        lambda **_: [
            {"ts_code": "000001.SZ", "name": "平安银行", "pct_chg": 7.0, "order": 1},
            {"ts_code": "000002.SZ", "name": "万科A", "pct_chg": 3.0, "order": 2},
            {"ts_code": "000003.SZ", "name": "样本股", "pct_chg": 2.9, "order": 3},
        ],
    )

    items = service._hot_signal_items(limit=3)

    assert [item.impact_level for item in items] == ["HIGH", "MEDIUM", "LOW"]


def test_dragon_tiger_and_industry_signal_impact_level_golden(monkeypatch) -> None:
    monkeypatch.setattr(
        service,
        "fetch_dragon_tiger",
        lambda **_: {
            "items": [
                {"ts_code": "000001.SZ", "name": "平安银行", "net_buy_amt": 50_000_000, "trade_date": "2026-06-15"},
                {"ts_code": "000002.SZ", "name": "万科A", "net_buy_amt": -10_000_000, "trade_date": "2026-06-15"},
                {"ts_code": "000003.SZ", "name": "样本股", "net_buy_amt": 9_999_999, "trade_date": "2026-06-15"},
            ]
        },
    )
    monkeypatch.setattr(
        service,
        "fetch_industry_fund_flow",
        lambda **_: {
            "source_quality": "live",
            "fetched_at": "2026-06-15T14:30:00",
            "items": [
                {"name": "银行", "main_net_amt": 30_852_010_600},
                {"name": "地产", "main_net_amt": -3_233_777_800},
                {"name": "传媒", "main_net_amt": 3_233_777_799},
            ]
        },
    )

    dragon_items = service._dragon_tiger_signal_items(limit=3)
    industry_items = service._industry_fund_flow_signal_items(limit=3)

    assert [item.impact_level for item in dragon_items] == ["HIGH", "MEDIUM", "LOW"]
    assert [item.impact_level for item in industry_items] == ["HIGH", "MEDIUM", "LOW"]


def test_stock_fund_flow_signal_impact_level_golden(monkeypatch) -> None:
    def fake_fund_flow(ts_code: str, **_: object) -> dict[str, object]:
        values = {
            "000001.SZ": 100_000_000,
            "000002.SZ": -20_000_000,
            "000003.SZ": 19_999_999,
        }
        return {"name": ts_code, "latest": {"main_net": values[ts_code], "time": "14:30"}}

    monkeypatch.setattr(service, "fetch_realtime_fund_flow", fake_fund_flow)

    assert service._stock_fund_flow_signal_item("000001.SZ").impact_level == "HIGH"
    assert service._stock_fund_flow_signal_item("000002.SZ").impact_level == "MEDIUM"
    assert service._stock_fund_flow_signal_item("000003.SZ").impact_level == "LOW"


def test_capital_layer_signal_impact_levels_and_emit_gates(monkeypatch) -> None:
    monkeypatch.setattr(
        service,
        "fetch_capital_layer_snapshot",
        lambda _ts_code: {
            "margin_trading": {
                "latest_balance_change_pct": 8.0,
                "latest": {"trade_date": "2026-06-15", "rzrqye": 1_000_000, "rzmre": 100_000, "rqye": 10_000},
            },
            "holder_num": {
                "latest": {"holder_num": 1000, "holder_num_change_pct": 8.0, "end_date": "2026-06-15"}
            },
            "unlock_warnings": {"summary": {"upcoming_count": 1, "upcoming_market_cap": 1_000_000_000}},
            "block_trades": {"summary": {"count": 1, "amount_total": 50_000_000, "discount_count": 1}},
            "dividend_history": {
                "items": [{"cash_dividend": 0.1, "ex_dividend_date": "2026-06-15"}],
                "summary": {"latest_cash_dividend": 0.1, "cash_dividend_count": 1},
            },
        },
    )

    items = service._capital_layer_signal_items("000001.SZ")

    assert [item.impact_level for item in items] == ["HIGH", "MEDIUM", "HIGH", "MEDIUM", "LOW"]

    monkeypatch.setattr(
        service,
        "fetch_capital_layer_snapshot",
        lambda _ts_code: {
            "margin_trading": {
                "latest_balance_change_pct": 0.99,
                "latest": {"trade_date": "2026-06-15", "rzrqye": 1_000_000},
            },
            "holder_num": {"latest": {"holder_num": 1000, "holder_num_change_pct": 4.99}},
            "unlock_warnings": {"summary": {"upcoming_count": 0, "upcoming_market_cap": 0}},
            "block_trades": {"summary": {"count": 0, "amount_total": 0}},
            "dividend_history": {"summary": {}},
        },
    )

    assert service._capital_layer_signal_items("000001.SZ") == []
