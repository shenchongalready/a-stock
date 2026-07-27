"""K-25 goldens for bounded execution state and net trade statistics."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from src.quant.backtest.models import TradeRecord
from src.quant.backtest.validation import monte_carlo_test, trade_net_pnl, walk_forward_analysis
from src.services.stock import quant_backtest_service as service

pytestmark = pytest.mark.unit

CODE = "000001.SZ"
INITIAL_CAPITAL = 100_000.0


@pytest.fixture(autouse=True)
def _make_validation_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        service,
        "_validation_results",
        lambda **_kwargs: {"monte_carlo": {}, "bootstrap": {}, "walk_forward": {}},
    )


def _request(*, start: date, end: date) -> dict:
    return {
        "strategy": "ma_cross_long_only",
        "start_date": start,
        "end_date": end,
        "params": {"fast": 2, "slow": 3},
        "initial_capital": INITIAL_CAPITAL,
        "seed": 42,
        "validation": {},
        "tradable_universe": {},
    }


def _rising_panel(*, history_start: str, end: str) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
    index = pd.date_range(history_start, end, freq="D")
    anchor = pd.Timestamp("2026-06-01")
    closes = [100.0 + float((timestamp - anchor).days) for timestamp in index]
    close = pd.DataFrame({CODE: closes}, index=index)
    panel = {
        "close": close,
        "high": close + 0.2,
        "low": close - 0.2,
        "amount": pd.DataFrame({CODE: [1_000_000.0] * len(index)}, index=index),
        "pct_chg": pd.DataFrame({CODE: [0.0] * len(index)}, index=index),
    }
    return panel, close.copy()


def _run(*, history_start: str, start: date, end: date) -> dict:
    panel, signal_close = _rising_panel(history_start=history_start, end=end.isoformat())
    return service._run_ma_cross_long_only(
        panel=panel,
        signal_close=signal_close,
        request=_request(start=start, end=end),
    )


def _trade(
    *,
    pnl: float,
    commission: float,
    entry_time: pd.Timestamp,
    exit_time: pd.Timestamp,
) -> TradeRecord:
    return TradeRecord(
        symbol=CODE,
        direction=1,
        entry_price=10.0,
        exit_price=11.0,
        entry_time=entry_time,
        exit_time=exit_time,
        size=100.0,
        leverage=1.0,
        pnl=pnl,
        pnl_pct=0.1,
        exit_reason="signal",
        holding_bars=1,
        commission=commission,
    )


def test_warmup_signal_cannot_create_pre_start_state_or_cost() -> None:
    requested_day = date(2026, 7, 1)

    result = _run(history_start="2026-06-20", start=requested_day, end=requested_day)

    assert result["equity_curve"] == [{"date": requested_day.isoformat(), "equity": INITIAL_CAPITAL}]
    assert result["trades"] == []
    assert result["execution"]["transaction_cost"] == 0.0
    assert result["execution"]["cost_breakdown"]["events_sample"] == []
    assert result["summary"]["start_date"] == requested_day.isoformat()
    assert result["summary"]["end_date"] == requested_day.isoformat()
    assert result["summary"]["samples"] == 1


@pytest.mark.parametrize("history_start", ["2026-06-20", "2026-06-29"])
def test_first_in_range_close_signal_executes_on_next_valid_bar(history_start: str) -> None:
    start = date(2026, 7, 1)
    end = date(2026, 7, 3)

    result = _run(history_start=history_start, start=start, end=end)

    assert [point["date"] for point in result["equity_curve"]] == [
        "2026-07-01",
        "2026-07-02",
        "2026-07-03",
    ]
    assert result["equity_curve"][0]["equity"] == INITIAL_CAPITAL
    assert result["summary"]["samples"] == 3
    assert len(result["trades"]) == 1
    trade = result["trades"][0]
    assert trade["entry_time"].startswith("2026-07-02")
    assert trade["exit_time"].startswith("2026-07-03")
    events = result["execution"]["cost_breakdown"]["events_sample"]
    assert [(event["as_of"], event["side"]) for event in events] == [
        ("2026-07-02", "buy"),
        ("2026-07-03", "sell"),
    ]


def test_net_pnl_is_the_single_win_and_validation_basis() -> None:
    index = pd.date_range("2026-07-01", periods=8, freq="D")
    gross_trades = [
        _trade(pnl=9.0, commission=10.0, entry_time=index[0], exit_time=index[1]),
        _trade(pnl=10.0, commission=10.0, entry_time=index[1], exit_time=index[2]),
        _trade(pnl=11.0, commission=10.0, entry_time=index[2], exit_time=index[3]),
    ]
    net_equivalent = [
        _trade(
            pnl=trade_net_pnl(trade),
            commission=0.0,
            entry_time=trade.entry_time,
            exit_time=trade.exit_time,
        )
        for trade in gross_trades
    ]
    equity = pd.Series(
        [INITIAL_CAPITAL, INITIAL_CAPITAL - 1, INITIAL_CAPITAL - 1, INITIAL_CAPITAL] + [INITIAL_CAPITAL] * 4,
        index=index,
    )

    assert [trade_net_pnl(trade) for trade in gross_trades] == [-1.0, 0.0, 1.0]
    summary = service._summary(equity, gross_trades)
    assert summary["wins"] == 1
    assert summary["win_rate"] == pytest.approx(1 / 3)
    assert monte_carlo_test(gross_trades, INITIAL_CAPITAL, n_simulations=20, seed=42) == monte_carlo_test(
        net_equivalent,
        INITIAL_CAPITAL,
        n_simulations=20,
        seed=42,
    )
    gross_walk_forward = walk_forward_analysis(equity, gross_trades, n_windows=2)
    net_walk_forward = walk_forward_analysis(equity, net_equivalent, n_windows=2)
    assert gross_walk_forward == net_walk_forward
    assert gross_walk_forward["windows"][0]["win_rate"] == pytest.approx(1 / 3, abs=1e-4)


def test_public_trade_shape_keeps_gross_pnl_and_commission() -> None:
    timestamp = pd.Timestamp("2026-07-01")
    trade = _trade(pnl=9.0, commission=10.0, entry_time=timestamp, exit_time=timestamp + pd.Timedelta(days=1))

    public = service._trade_to_dict(trade)

    assert set(public) == {
        "symbol",
        "direction",
        "entry_price",
        "exit_price",
        "entry_time",
        "exit_time",
        "size",
        "pnl",
        "pnl_pct",
        "exit_reason",
        "holding_bars",
        "commission",
    }
    assert public["pnl"] == 9.0
    assert public["pnl_pct"] == 0.1
    assert public["commission"] == 10.0
