"""公式科学性维修复车 F(2026-07-11):FA3-BT-1 回测复权收益链·四消费面。

探针坐实:全回测链 raw close 复利跨除权把断层算收益(P-20 002594 raw MDD -77% vs 复权
-31%·高分红低估/除权假死叉)。四面改 pct_chg(P-8 已证=复权日收益)/adj_factor 复权,
缺行回落 raw(不臆造)。测试序列统一用「10 送 10 除权日 close 腰斩」形:修前 equity 假
-50% 断崖,修后连续。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from src.services.research_portfolio.backtest import _equity_summary, _portfolio_equity_curve
from src.services.stock.backtest_service import _run
from src.services.stock.quant_backtest_service import _simulate_a_share_execution
from src.services.trade_plan_review_service import _anchor_adjusted_ret

pytestmark = pytest.mark.unit

# 除权序列:200 → 201(+0.5%) → 除权腰斩 100.5(复权真实收益 0%) → 101(+0.4975%)
_CLOSES = [200.0, 201.0, 100.5, 101.0]
_PCTS = [None, 0.5, 0.0, 0.4975]
_DATES = ["2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09"]


# ---- ① backtest_service._run -----------------------------------------------

def test_f1_run_equity_uses_pct_chg_across_ex_dividend() -> None:
    result = _run("002594.SZ", [1, 1, 1, 1], _CLOSES, _DATES, pct_chgs=_PCTS)
    curve = [point["equity"] for point in result["equity_curve"]]
    assert min(curve) > 0.9  # 复权链:除权日无 -50% 假断崖(仅剩 bp 级交易成本)
    assert result["summary"]["max_drawdown"] > -0.05


def test_f1_run_without_pct_chg_falls_back_to_raw() -> None:
    result = _run("002594.SZ", [1, 1, 1, 1], _CLOSES, _DATES)
    curve = [point["equity"] for point in result["equity_curve"]]
    assert min(curve) < 0.6  # 回落径=修前 raw 口径(除权断崖仍在·不臆造因子)


# ---- ② quant_backtest_service._simulate_a_share_execution -------------------

def test_f2_quant_simulate_uses_pct_chg_across_ex_dividend() -> None:
    idx = pd.to_datetime(_DATES)
    close = pd.DataFrame({"002594.SZ": _CLOSES}, index=idx)
    pct = pd.DataFrame({"002594.SZ": [float("nan"), 0.5, 0.0, 0.4975]}, index=idx)
    flags = pd.DataFrame({"002594.SZ": [False] * 4}, index=idx)
    signal = pd.DataFrame({"002594.SZ": [1.0] * 4}, index=idx)

    equity, _trades, _execution = _simulate_a_share_execution(
        signal=signal, close=close, limit_up=flags, limit_down=flags, initial_capital=100000.0, pct_chg=pct
    )
    # idx1 买入持有;idx2 除权日:pct_chg=0 → equity 环比 1.0(修前 raw 环比=0.5 腰斩)
    ratio = float(equity.iloc[2]) / float(equity.iloc[1])
    assert ratio == pytest.approx(1.0, abs=1e-9)


def test_f2_quant_simulate_falls_back_to_raw_when_pct_missing() -> None:
    idx = pd.to_datetime(_DATES)
    close = pd.DataFrame({"002594.SZ": _CLOSES}, index=idx)
    flags = pd.DataFrame({"002594.SZ": [False] * 4}, index=idx)
    signal = pd.DataFrame({"002594.SZ": [1.0] * 4}, index=idx)

    equity, _trades, _execution = _simulate_a_share_execution(
        signal=signal, close=close, limit_up=flags, limit_down=flags, initial_capital=100000.0
    )
    ratio = float(equity.iloc[2]) / float(equity.iloc[1])
    assert ratio == pytest.approx(0.5, abs=1e-9)  # 回落径=修前 raw 口径


# ---- ③ research_portfolio 组合曲线 + MDD ------------------------------------

def _rp_rows(with_pct: bool) -> dict[str, list[dict]]:
    days = [date(2026, 7, 6), date(2026, 7, 7), date(2026, 7, 8), date(2026, 7, 9)]
    rows = []
    for day, close, pct in zip(days, _CLOSES, _PCTS):
        row = {"trade_date": day, "close": Decimal(str(close))}
        if with_pct:
            row["pct_chg"] = pct
        rows.append(row)
    return {"002594.SZ": rows}


def test_f3_portfolio_curve_adjusted_and_mdd(monkeypatch: pytest.MonkeyPatch) -> None:
    positions = [{"ts_code": "002594.SZ", "target_weight": Decimal("1")}]
    curve, coverage = _portfolio_equity_curve(positions, _rp_rows(with_pct=True))
    assert coverage["status"] == "ready"
    equities = [point["equity"] for point in curve]
    assert min(equities) > 0.99  # 复权链连续:无除权假回撤
    assert curve[2]["daily_return"] == pytest.approx(0.0, abs=1e-9)
    assert _equity_summary(curve)["max_drawdown"] == pytest.approx(0.0, abs=1e-6)


def test_f3_portfolio_curve_falls_back_to_raw_without_pct() -> None:
    positions = [{"ts_code": "002594.SZ", "target_weight": Decimal("1")}]
    curve, _coverage = _portfolio_equity_curve(positions, _rp_rows(with_pct=False))
    equities = [point["equity"] for point in curve]
    assert min(equities) < 0.6  # 回落径=修前 raw 口径(指数行/因子缺同此径)
    assert _equity_summary(curve)["max_drawdown"] < -0.4


# ---- ④ B-5 双锚收益基 --------------------------------------------------------

def test_f4_anchor_ret_adjusted_across_ex_dividend() -> None:
    bar = {"trade_date": date(2026, 7, 8), "close": 100.5, "adj_factor": 2.0}
    ret, basis = _anchor_adjusted_ret(200.0, 1.0, bar)
    assert basis == "adj_factor"
    assert ret == pytest.approx(0.005, abs=1e-9)  # (100.5×2 − 200×1)/200 = +0.5%
    raw = (100.5 - 200.0) / 200.0
    assert raw < -0.49  # 修前口径符号翻转,对照钉死


def test_f4_anchor_ret_falls_back_to_raw_when_adj_missing() -> None:
    bar = {"trade_date": date(2026, 7, 8), "close": 100.5, "adj_factor": None}
    ret, basis = _anchor_adjusted_ret(200.0, 1.0, bar)
    assert basis == "raw_close"
    assert ret == pytest.approx((100.5 - 200.0) / 200.0, abs=1e-9)
    ret2, basis2 = _anchor_adjusted_ret(200.0, None, {"trade_date": date(2026, 7, 8), "close": 100.5, "adj_factor": 2.0})
    assert basis2 == "raw_close"  # 锚端缺同回落
