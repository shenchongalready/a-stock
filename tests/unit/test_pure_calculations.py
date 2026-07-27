from datetime import date, datetime
from decimal import Decimal

import pandas as pd
import pytest

from src.services.stock import backtest_service, quant_backtest_service
from src.services.market import tradable_universe_service
from src.services.factor import factor_service
from src.services.account.account_workspace_service import replay_account_positions
from src.utils.coercion import date_string, parse_date, parse_json, to_float


pytestmark = pytest.mark.unit


def test_factor_pure_stats_helpers() -> None:
    assert factor_service._zscore([1.0, 2.0, 3.0]) == pytest.approx([-1.224744871, 0.0, 1.224744871])

    winsorized = factor_service._winsorized_zscores([1.0, 2.0, 3.0, 100.0])
    assert winsorized is not None
    assert len(winsorized) == 4
    assert sum(winsorized) == pytest.approx(0.0)

    assert factor_service._market_cap_bucket(10.0, [20.0, 50.0]) == 1
    assert factor_service._market_cap_bucket(35.0, [20.0, 50.0]) == 2
    assert factor_service._market_cap_bucket(80.0, [20.0, 50.0]) == 3
    assert factor_service._icir([0.1, 0.2, 0.3]) == pytest.approx(2.0)


def test_factor_composite_missing_uses_neutral_score() -> None:
    stats = factor_service._composite_from_factors(
        [{"key": "quality", "score": 100.0}, {"key": "growth", "score": None}],
        {"quality": 0.75, "growth": 0.25},
    )

    assert stats["score"] == pytest.approx(87.5)
    assert stats["coverage"] == pytest.approx(0.75)
    assert stats["missing_weight"] == pytest.approx(0.25)


def test_tradable_status_pure_rules() -> None:
    as_of = date(2026, 6, 17)
    base = {
        "ts_code": "000001.SZ",
        "as_of_date": as_of,
        "trade_date": as_of,
        "name": "平安银行",
        "status": "L",
        "list_date": date(1991, 4, 3),
        "avg_amount": 10_000.0,
        "pct_chg": 3.0,
    }

    ok = tradable_universe_service.evaluate_tradable_status(base)
    st = tradable_universe_service.evaluate_tradable_status({**base, "name": "*ST测试"})
    suspended = tradable_universe_service.evaluate_tradable_status({**base, "trade_date": date(2026, 6, 16)})
    limit_up = tradable_universe_service.evaluate_tradable_status({**base, "pct_chg": 9.9})
    limit_down = tradable_universe_service.evaluate_tradable_status({**base, "pct_chg": -9.9})

    assert ok["is_tradable"] is True and ok["can_enter"] is True and ok["can_exit"] is True
    assert st["is_tradable"] is False and "st_stock" in st["reasons"]
    assert suspended["is_tradable"] is False and "suspended_or_no_quote" in suspended["reasons"]
    assert limit_up["is_tradable"] is True and limit_up["can_enter"] is False
    assert limit_down["is_tradable"] is True and limit_down["can_exit"] is False


def test_single_stock_backtest_execution_constraints_are_pure() -> None:
    result = backtest_service._run(
        "000001.SZ",
        decisions=[1, 1, 0, 0],
        closes=[10.0, 11.0, 12.0, 13.0],
        dates=["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"],
        limit_up=[False, True, False, False],
        limit_down=[False, False, False, False],
    )

    assert result["execution"]["t_plus_one"] is True
    assert result["execution"]["blocked_orders"]["limit_up_buy"] == 1
    assert result["execution"]["transaction_cost"] > 0
    assert result["trades"][0]["action"] == "BUY"
    assert result["trades"][0]["date"] == "2026-01-03"


def test_multi_asset_backtest_execution_constraints_are_pure() -> None:
    idx = pd.date_range("2026-01-01", periods=5, freq="D")
    close = pd.DataFrame({"000001.SZ": [10.0, 11.0, 12.0, 13.0, 14.0]}, index=idx)
    signal = pd.DataFrame({"000001.SZ": [1.0, 1.0, 0.0, 0.0, 0.0]}, index=idx)
    limit_up = pd.DataFrame({"000001.SZ": [False, True, False, False, False]}, index=idx)
    limit_down = pd.DataFrame({"000001.SZ": [False, False, False, False, False]}, index=idx)

    equity, trades, execution = quant_backtest_service._simulate_a_share_execution(
        signal=signal,
        close=close,
        limit_up=limit_up,
        limit_down=limit_down,
        initial_capital=1_000_000.0,
    )

    assert execution["t_plus_one"] is True
    assert execution["blocked_orders"]["limit_up_buy"] == 1
    assert execution["transaction_cost"] > 0
    assert trades[0].entry_time == idx[2]
    assert trades[0].exit_time > trades[0].entry_time
    assert equity.iloc[-1] < 1_000_000.0 * (14.0 / 10.0)


def test_account_replay_weighted_cost_and_realized_pnl() -> None:
    positions = replay_account_positions(
        [
            {"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "BUY", "quantity": 100, "price": 10, "fee": 1, "tax": 0},
            {"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "BUY", "quantity": 100, "price": 12, "fee": 1, "tax": 0},
            {"ts_code": "000001.SZ", "stock_name": "平安银行", "side": "SELL", "quantity": 50, "price": 13, "fee": 0.5, "tax": 0.5},
        ]
    )

    row = positions["000001.SZ"]
    assert row["quantity"] == Decimal("150")
    assert row["cost"] == Decimal("1651.5")
    assert row["cost"] / row["quantity"] == Decimal("11.01")
    assert row["realized_pnl"] == Decimal("98.50")


def test_coercion_utils_are_pure_and_conservative() -> None:
    assert to_float("12.5") == 12.5
    assert to_float("") is None
    assert parse_date("20260617") == date(2026, 6, 17)
    assert parse_date(datetime(2026, 6, 17, 10, 30)) == date(2026, 6, 17)
    assert date_string("2026-06-17 15:00:00") == "2026-06-17"
    assert parse_json('{"a": 1}', {}) == {"a": 1}
    assert parse_json("not-json", {"fallback": True}) == {"fallback": True}
