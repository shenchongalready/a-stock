"""公式科学性维修复车 G(2026-07-11):估值小刀批 ②VAL-02/③RS-4/④RS-5/⑥win_rate
+ 裁定后续落 ①VAL-04(案A 字段分型同期比)/⑤FA3-BT-2(案A′ 成本名义额直减)。
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.config import decision_thresholds as thresholds
from src.services.factor.factor_parts.primitives import _score_lower_better
from src.services.portfolio import position_sizing_service
from src.services.stock import analytics_service
from src.services.stock.backtest_service import _run
from src.services.stock.quant_backtest_service import _simulate_a_share_execution

pytestmark = pytest.mark.unit


# ---- ② VAL-02 负值防御闸 -----------------------------------------------------

def test_g2_negative_pe_returns_none_not_full_score() -> None:
    # 修前:(60-(-5))/(60-10)*100=130 → clamp 100 满分(亏损股得最优估值分)
    assert _score_lower_better(-5.0, best=10.0, worst=60.0) is None


def test_g2_zero_value_not_blocked() -> None:
    # debt_to_assets=0(无债)合法且应得满分——闸取「负值」不取「非正」防误伤
    assert _score_lower_better(0.0, best=0.1, worst=0.9) == 100.0


def test_g2_positive_values_unchanged() -> None:
    assert _score_lower_better(10.0, best=10.0, worst=60.0) == 100.0
    assert _score_lower_better(60.0, best=10.0, worst=60.0) == 0.0
    assert _score_lower_better(35.0, best=10.0, worst=60.0) == 50.0


# ---- ③ RS-4 震荡罚减真生效 ---------------------------------------------------

def _policy(phase: str) -> dict:
    return position_sizing_service._portfolio_policy(
        phase=phase,
        risk_level="LOW",
        confidence={"score": 80},
        factor_budget={},
        stress_tests={},
        max_single_weight=0.20,
        max_industry_weight=0.35,
        max_drawdown_budget=0.12,
    )


def test_g3_neutral_phase_triggers_sideways_penalty() -> None:
    neutral = _policy("neutral")
    risk_on = _policy("risk_on")
    delta = risk_on["target_equity_exposure"] - neutral["target_equity_exposure"]
    assert delta == pytest.approx(thresholds.POSITION_SIDEWAYS_TARGET_PENALTY, abs=1e-9)
    assert any("市场震荡" in rule for rule in neutral["rules"])


def test_g3_risk_off_penalty_unchanged() -> None:
    pullback = _policy("pullback")
    risk_on = _policy("risk_on")
    delta = risk_on["target_equity_exposure"] - pullback["target_equity_exposure"]
    assert delta == pytest.approx(thresholds.POSITION_PULLBACK_TARGET_PENALTY, abs=1e-9)


# ---- ④ RS-5 资产轴统一 -------------------------------------------------------

def _exposure(equity_ratio: float) -> dict:
    return {
        "account_id": 1,
        "scope": "account",
        "market_regime": {"market_phase": "risk_on", "market_label": "风险偏好回升"},
        "risk_level": "LOW",
        "confidence": {"score": 80},
        "factor_budget": {},
        "stress_tests": {},
        "current_equity_ratio": equity_ratio,
        "current_cash_ratio": 1 - equity_ratio,
        "industry_exposure": [{"industry": "银行", "weight": 1.0}],
        "position_factor_details": [
            {
                "ts_code": "000001.SZ",
                "stock_name": "平安银行",
                "weight": 1.0,  # 股票市值空间满仓单票
                "composite_score": 70.0,
                "scores": {},
                "industry": "银行",
                "missing_factors": [],
            }
        ],
    }


@pytest.fixture(autouse=True)
def _stub_tradable(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        position_sizing_service,
        "_tradable_for_suggestion",
        lambda ts_code: {"can_enter": True, "reasons": []},
    )


def test_g4_suggestions_use_asset_weight_axis() -> None:
    # 高现金账户:股票空间 weight 1.0 × equity_ratio 0.3 → 资产轴 0.3
    out = position_sizing_service.generate_position_suggestions(exposure=_exposure(0.3), max_drawdown_budget=0.12)
    row = out["suggestions"][0]
    assert row["current_weight"] == pytest.approx(0.3, abs=1e-6)
    # 与 target_equity_exposure(资产轴)同轴:gross(≤0.3 量级)远低于 0.85 → 不再被跨轴压缩
    assert not any("按" in reason and "压缩" in reason for reason in row["key_reasons"])


def test_g4_full_equity_account_degenerates_to_old_axis() -> None:
    # equity_ratio=1 时资产轴=股票轴(恒等退化·旧行为保持)
    out = position_sizing_service.generate_position_suggestions(exposure=_exposure(1.0), max_drawdown_budget=0.12)
    assert out["suggestions"][0]["current_weight"] == pytest.approx(1.0, abs=1e-6)


# ---- ⑥ win_rate 复权判胜负 ---------------------------------------------------

_G6_DATES = ["2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09"]


def test_g6_win_across_ex_dividend() -> None:
    # 除权腰斩:raw sell 101 < entry 200(修前误判负),复权持仓收益 ≈ +0.5% → 胜
    closes = [200.0, 201.0, 100.5, 101.0]
    pcts = [None, 0.5, 0.0, 0.4975]
    result = _run("002594.SZ", [1, 1, 0, 0], closes, _G6_DATES, pct_chgs=pcts)
    assert result["summary"]["trades"] == 1
    assert result["summary"]["wins"] == 1  # 修前 raw 价比=0


def test_g6_no_corporate_action_matches_old_verdict() -> None:
    up = _run("000001.SZ", [1, 1, 0, 0], [100.0, 101.0, 102.0, 103.0], _G6_DATES)
    down = _run("000001.SZ", [1, 1, 0, 0], [100.0, 99.0, 98.0, 97.0], _G6_DATES)
    assert up["summary"]["wins"] == 1  # 无除权:与旧口径同判
    assert down["summary"]["wins"] == 0


# ---- ① VAL-04 案A:累计型字段同期比 -------------------------------------------

def _stub_indicators(monkeypatch: pytest.MonkeyPatch, rows_latest_first: list[dict]) -> None:
    monkeypatch.setattr(
        analytics_service._FUNDAMENTAL_STORE,
        "list_financial_indicators",
        lambda **kwargs: rows_latest_first,
    )


def _row(end_date: str, roe: float | None, debt: float | None) -> dict:
    return {"end_date": end_date, "roe": roe, "debt_to_assets": debt}


def test_g1_cumulative_field_not_fake_down_across_quarters(monkeypatch: pytest.MonkeyPatch) -> None:
    # 窗口=[2024年报 roe 20, 2025Q1 累计 roe 5]:修前首尾比 → DOWN 伪信号;
    # 修后同期比基数(2024Q1)不在窗口 → UNKNOWN 诚实缺失(不伪 DOWN)
    _stub_indicators(monkeypatch, [_row("2025-03-31", 5.0, 30.0), _row("2024-12-31", 20.0, 40.0)])
    trends = analytics_service.analyze_financial_trends("000001.SZ", periods=2)["trends"]
    assert trends["roe"]["direction"] == "UNKNOWN"
    assert trends["roe"]["improving"] is None
    assert trends["roe"]["trend_basis"] == "yoy_aligned"


def test_g1_cumulative_field_yoy_aligned_direction(monkeypatch: pytest.MonkeyPatch) -> None:
    # 含去年同期(2024Q1 roe 4):2025Q1 roe 5 vs 4 → UP(真同比改善·与年报 20 无关)
    _stub_indicators(
        monkeypatch,
        [_row("2025-03-31", 5.0, 30.0), _row("2024-12-31", 20.0, 40.0), _row("2024-03-31", 4.0, 50.0)],
    )
    trends = analytics_service.analyze_financial_trends("000001.SZ", periods=3)["trends"]
    assert trends["roe"]["direction"] == "UP"
    assert trends["roe"]["improving"] is True


def test_g1_point_in_time_field_keeps_first_last(monkeypatch: pytest.MonkeyPatch) -> None:
    # debt_to_assets 时点型:首尾比原样(40→30 DOWN·越低越好 improving=True)
    _stub_indicators(monkeypatch, [_row("2025-03-31", 5.0, 30.0), _row("2024-12-31", 20.0, 40.0)])
    trends = analytics_service.analyze_financial_trends("000001.SZ", periods=2)["trends"]
    assert trends["debt_to_assets"]["direction"] == "DOWN"
    assert trends["debt_to_assets"]["improving"] is True
    assert trends["debt_to_assets"]["trend_basis"] == "first_last"


# ---- ⑤ FA3-BT-2 案A′:篮子成本名义额直减 --------------------------------------

def test_g5_basket_cost_not_inflated_n_times() -> None:
    # 2 股篮子同日买入:修前 equity×(r1+r2)=名义成本×N 高估;修后降幅==transaction_cost(三账合一)
    idx = pd.to_datetime(_G6_DATES)
    close = pd.DataFrame({"A.SZ": [10.0] * 4, "B.SZ": [20.0] * 4}, index=idx)
    flags = pd.DataFrame({"A.SZ": [False] * 4, "B.SZ": [False] * 4}, index=idx)
    signal = pd.DataFrame({"A.SZ": [1.0] * 4, "B.SZ": [1.0] * 4}, index=idx)

    equity, _trades, execution = _simulate_a_share_execution(
        signal=signal, close=close, limit_up=flags, limit_down=flags, initial_capital=100000.0
    )
    # 价格恒定=零持仓收益 → 末值恒等 initial − transaction_cost(三账合一);
    # 修前 equity×(1−rate) 全额扣 → 末值 ≈ initial − N×transaction_cost(N=2 高估)
    assert execution["transaction_cost"] > 0
    assert float(equity.iloc[-1]) == pytest.approx(100000.0 - execution["transaction_cost"], rel=1e-9)
    assert execution["cost_clamped"] == 0
