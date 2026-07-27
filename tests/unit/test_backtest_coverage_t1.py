"""K-24 fixed-weight coverage and end-of-backtest T+1 liquidation goldens."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
import pytest

from src.services.account import account_backtest_service as account_bt
from src.services.research_portfolio.backtest import _portfolio_equity_curve
from src.services.stock.quant_backtest_service import _simulate_a_share_execution

pytestmark = pytest.mark.unit

A = "000001.SZ"
B = "600519.SH"
D1 = date(2026, 7, 1)
D2 = date(2026, 7, 2)
D3 = date(2026, 7, 3)
D4 = date(2026, 7, 6)
POSITIONS = [
    {"ts_code": A, "target_weight": Decimal("0.5")},
    {"ts_code": B, "target_weight": Decimal("0.5")},
]


def _bars(*days: date, close: str = "100", pct: str | None = "0") -> list[dict]:
    return [
        {"trade_date": day, "close": Decimal(close), "pct_chg": Decimal(pct) if pct is not None else None}
        for day in days
    ]


def test_late_start_begins_at_common_day_one_and_marks_partial() -> None:
    curve, coverage = _portfolio_equity_curve(
        POSITIONS,
        {
            A: _bars(D1, D2, D3),
            B: [
                # 首 bar 即使携历史 pct，也只是该标的归一化锚，不能制造组合首日收益。
                {"trade_date": D2, "close": Decimal("100"), "pct_chg": Decimal("25")},
                {"trade_date": D3, "close": Decimal("100"), "pct_chg": Decimal("0")},
            ],
        },
    )

    assert [point["date"] for point in curve] == [D2.isoformat(), D3.isoformat()]
    assert [point["equity"] for point in curve] == pytest.approx([1.0, 1.0])
    assert curve[0]["daily_return"] == 0.0
    assert all(point["active_weight"] == pytest.approx(1.0) for point in curve)
    assert coverage["status"] == "partial"
    assert coverage["by_code"][A]["status"] == "ready"
    assert coverage["by_code"][B]["status"] == "partial"
    assert coverage["missing_count"] == 0


def test_same_start_constant_prices_remain_ready() -> None:
    curve, coverage = _portfolio_equity_curve(
        POSITIONS,
        {A: _bars(D1, D2), B: _bars(D1, D2)},
    )

    assert [point["equity"] for point in curve] == pytest.approx([1.0, 1.0])
    assert coverage["status"] == "ready"
    assert all(item["status"] == "ready" for item in coverage["by_code"].values())


def test_cash_weight_is_included_in_one_point_normalization() -> None:
    positions = [
        {"ts_code": A, "target_weight": Decimal("0.4")},
        {"ts_code": B, "target_weight": Decimal("0.4")},
    ]
    curve, coverage = _portfolio_equity_curve(positions, {A: _bars(D1, D2), B: _bars(D1, D2)})

    assert curve[0]["equity"] == pytest.approx(1.0)
    assert curve[0]["active_weight"] == pytest.approx(0.8)
    assert coverage["status"] == "ready"


def test_missing_middle_bar_holds_weight_and_last_adjusted_value() -> None:
    quotes = {
        A: _bars(D1, D2, D3),
        B: [
            {"trade_date": D1, "close": Decimal("100"), "pct_chg": None},
            {"trade_date": D3, "close": Decimal("110"), "pct_chg": Decimal("10")},
        ],
    }
    curve, coverage = _portfolio_equity_curve(POSITIONS, quotes)

    assert [point["equity"] for point in curve] == pytest.approx([1.0, 1.0, 1.05])
    assert curve[1]["active_weight"] == pytest.approx(1.0)
    assert coverage["status"] == "partial"
    assert coverage["by_code"][B]["status"] == "partial"


def test_all_missing_or_non_overlapping_ranges_return_honest_empty_curve() -> None:
    all_missing, missing_coverage = _portfolio_equity_curve(POSITIONS, {A: _bars(D1, D2), B: []})
    no_overlap, overlap_coverage = _portfolio_equity_curve(
        POSITIONS,
        {A: _bars(D1, D2), B: _bars(D3, D4)},
    )

    assert all_missing == []
    assert missing_coverage["status"] == "no_data"
    assert missing_coverage["by_code"][B] == {"data_points": 0, "status": "missing"}
    assert no_overlap == []
    assert overlap_coverage["status"] == "no_data"


def test_account_backtest_uses_same_common_start_kernel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(account_bt, "_STORE", SimpleNamespace(latest_synced_market_date=lambda: D3))
    monkeypatch.setattr(account_bt, "account_holdings_weights", lambda **_kwargs: {A: 0.5, B: 0.5})
    monkeypatch.setattr(account_bt, "get_stock_metadata_map", lambda _codes: {})
    monkeypatch.setattr(account_bt, "_daily_closes", lambda _codes, **_kwargs: {A: _bars(D1, D2, D3), B: _bars(D2, D3)})
    monkeypatch.setattr(
        account_bt,
        "_benchmark_curve",
        lambda *_args, **_kwargs: {"ts_code": "000300.SH", "summary": None, "equity_curve": []},
    )

    result = account_bt.account_backtest_report(
        user_id=7,
        account_id=3,
        start_date=D1,
        end_date=D3,
        as_of=D3,
    )

    assert result["available"] is True
    assert result["equity"] == [
        {"date": D2.isoformat(), "value": 1.0},
        {"date": D3.isoformat(), "value": 1.0},
    ]
    assert result["coverage"]["status"] == "partial"
    assert result["coverage"]["by_code"][B]["status"] == "partial"
    assert result["provenance"]["data_start"] == D2.isoformat()


def _execution(
    *,
    closes: list[float],
    signals: list[float],
    limit_down: list[bool] | None = None,
):
    index = pd.date_range("2026-07-01", periods=len(closes), freq="D")
    close = pd.DataFrame({A: closes}, index=index)
    signal = pd.DataFrame({A: signals}, index=index)
    flags_up = pd.DataFrame({A: [False] * len(index)}, index=index)
    flags_down = pd.DataFrame({A: limit_down or [False] * len(index)}, index=index)
    equity, trades, execution = _simulate_a_share_execution(
        signal=signal,
        close=close,
        limit_up=flags_up,
        limit_down=flags_down,
        initial_capital=100_000.0,
        cost_mode="legacy_flat",
    )
    return index, equity, trades, execution


def test_last_day_entry_stays_open_without_fake_sell_cost_or_trade() -> None:
    index, _equity, trades, execution = _execution(
        closes=[10.0, 11.0, 12.0],
        signals=[0.0, 1.0, 1.0],
    )

    assert trades == []
    assert execution["blocked_orders"]["t_plus_one_sell"] == 1
    events = execution["cost_breakdown"]["events_sample"]
    assert [(event["as_of"], event["side"]) for event in events] == [(str(index[-1].date()), "buy")]
    assert execution["transaction_cost"] == pytest.approx(events[0]["cost"])


def test_entry_has_next_day_valid_exit_and_costs_conserve() -> None:
    index, equity, trades, execution = _execution(
        closes=[10.0, 11.0, 12.0],
        signals=[1.0, 1.0, 1.0],
    )

    assert len(trades) == 1
    trade = trades[0]
    assert trade.exit_reason == "end_of_backtest"
    assert trade.entry_time == index[1]
    assert trade.exit_time == index[2]
    assert trade.holding_bars == 1
    events = execution["cost_breakdown"]["events_sample"]
    assert [event["side"] for event in events] == ["buy", "sell"]
    assert events[-1]["as_of"] == str(index[-1].date())
    assert equity.index[-1] == index[-1]
    event_cost = sum(float(event["cost"]) for event in events)
    assert execution["transaction_cost"] == pytest.approx(event_cost)
    assert trade.commission == pytest.approx(event_cost)
    expected_before_sell = (100_000.0 - float(events[0]["cost"])) * (12.0 / 11.0)
    assert equity.iloc[-1] == pytest.approx(expected_before_sell - float(events[-1]["cost"]))


def test_trailing_empty_price_stays_open_without_searching_older_price() -> None:
    _index, _equity, trades, execution = _execution(
        closes=[10.0, 11.0, 12.0, float("nan")],
        signals=[1.0, 1.0, 1.0, 1.0],
    )

    assert trades == []
    events = execution["cost_breakdown"]["events_sample"]
    assert [event["side"] for event in events] == ["buy"]
    assert execution["transaction_cost"] == pytest.approx(events[0]["cost"])


@pytest.mark.parametrize("terminal_price", [0.0, -1.0])
def test_non_positive_last_bar_stays_open(terminal_price: float) -> None:
    _index, _equity, trades, execution = _execution(
        closes=[10.0, 11.0, terminal_price],
        signals=[1.0, 1.0, 1.0],
    )

    assert trades == []
    events = execution["cost_breakdown"]["events_sample"]
    assert [event["side"] for event in events] == ["buy"]
    assert execution["transaction_cost"] == pytest.approx(events[0]["cost"])


def test_unknown_last_bar_limit_state_stays_open() -> None:
    _index, _equity, trades, execution = _execution(
        closes=[10.0, 11.0, 12.0],
        signals=[1.0, 1.0, 1.0],
        limit_down=[False, False, float("nan")],  # type: ignore[list-item]
    )

    assert trades == []
    events = execution["cost_breakdown"]["events_sample"]
    assert [event["side"] for event in events] == ["buy"]
    assert execution["transaction_cost"] == pytest.approx(events[0]["cost"])


def test_only_post_entry_limit_down_bars_leave_position_open() -> None:
    _index, _equity, trades, execution = _execution(
        closes=[10.0, 11.0, 10.0, 9.0],
        signals=[1.0, 1.0, 1.0, 1.0],
        limit_down=[False, False, True, True],
    )

    assert trades == []
    assert execution["blocked_orders"]["limit_down_sell"] == 1
    assert [event["side"] for event in execution["cost_breakdown"]["events_sample"]] == ["buy"]


def test_normal_signal_sell_still_closes_on_next_day() -> None:
    index, _equity, trades, execution = _execution(
        closes=[10.0, 11.0, 12.0],
        signals=[1.0, 0.0, 0.0],
    )

    assert len(trades) == 1
    assert trades[0].exit_reason == "signal"
    assert trades[0].entry_time == index[1]
    assert trades[0].exit_time == index[2]
    assert [event["side"] for event in execution["cost_breakdown"]["events_sample"]] == ["buy", "sell"]
