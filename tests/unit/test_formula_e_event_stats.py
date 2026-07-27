"""公式科学性维修复车 E(2026-07-11):ES-1 反应窗口径 + ES-2 复权收益。

ES-1:midnight event_time(00:00 整·日级时间戳占位·存量 71.88%)不再落 pre_open
(修前反应窗含触发日 T+0=信号可得前收益入窗·前视),按「披露日盘后可得」归
after_close——base=触发日收盘、反应窗自次一交易日起。
ES-2:事件收益跨除权不再用 raw close 直比(除权断层算成收益·333 行符号翻转),
两端 adj_factor 齐备走复权两点比;任一缺回落 raw(不臆造因子)+ basis 标记。
"""

from __future__ import annotations

from datetime import date, datetime

import pytest

import src.services.market.market_validator_service as mvs

pytestmark = pytest.mark.unit


def _q(trade_date: date, close: float, vol: float = 1000.0) -> dict:
    return {"trade_date": trade_date, "close": close, "vol": vol, "quote_source": "postgres_timescale"}


# ---- ES-1 反应窗口径 -------------------------------------------------------

def test_es1_midnight_event_time_is_after_close_session() -> None:
    session = mvs._event_session(
        event_time=datetime(2026, 7, 6, 0, 0),
        event_has_time=True,
        is_event_trade_day=True,
    )
    assert session == "after_close"


def test_es1_explicit_times_keep_existing_sessions() -> None:
    # midnight 专修,不误伤显式时刻:盘前/盘中/盘后口径原样
    cases = [
        (datetime(2026, 7, 6, 9, 0), "pre_open"),
        (datetime(2026, 7, 6, 10, 30), "intraday"),
        (datetime(2026, 7, 6, 15, 30), "after_close"),
        (datetime(2026, 7, 6, 0, 1), "pre_open"),  # 00:01 非整点占位·仍按显式盘前
    ]
    for event_time, expected in cases:
        assert (
            mvs._event_session(event_time=event_time, event_has_time=True, is_event_trade_day=True) == expected
        ), event_time


def test_es1_midnight_reaction_window_excludes_trigger_day(monkeypatch: pytest.MonkeyPatch) -> None:
    trigger = date(2026, 7, 6)  # 上榜日(交易日)
    next_day = date(2026, 7, 7)
    monkeypatch.setattr(mvs, "_quote_on_or_after", lambda ts, d: _q(trigger, 10.0))
    monkeypatch.setattr(mvs, "_quote_before", lambda ts, d: _q(date(2026, 7, 3), 9.5))
    monkeypatch.setattr(mvs, "_base_quote", lambda ts, d: _q(trigger, 10.0))
    monkeypatch.setattr(mvs, "_future_quotes", lambda ts, d, n: [_q(next_day, 10.5)])

    calendar = mvs._resolve_event_trading_window(
        ts_code="000001.SZ",
        event_time=datetime(2026, 7, 6, 0, 0),
        event_date=trigger,
        event_has_time=True,
    )

    assert calendar["event_session"] == "after_close"
    assert calendar["reaction_window_policy"] == "after_close_to_next_trade_date"
    assert calendar["base_trade_date"] == "2026-07-06"  # 基准=触发日收盘(信号可得点)
    assert calendar["effective_trade_date"] == "2026-07-07"  # 反应窗自次一交易日起=不含触发日


# ---- ES-2 复权收益 ---------------------------------------------------------

def test_es2_adjusted_return_crosses_ex_dividend() -> None:
    # 10 送 10 除权:base close 20(adj 1.0)→ 除权日 close 10.5(adj 2.0)
    # raw 直比 = -47.5%(符号翻转假信号);复权 = (10.5*2)/(20*1)-1 = +5%
    adj = {date(2026, 7, 6): 1.0, date(2026, 7, 7): 2.0}
    pct, basis = mvs._adjusted_pct_change(_q(date(2026, 7, 6), 20.0), _q(date(2026, 7, 7), 10.5), adj)
    assert basis == "adj_factor"
    assert pct == 5.0
    raw_pct = mvs._pct_change(20.0, 10.5)
    assert raw_pct is not None and raw_pct < 0  # 修前口径的符号翻转,对照钉死


def test_es2_adjusted_equals_raw_without_corporate_action() -> None:
    adj = {date(2026, 7, 6): 1.2345, date(2026, 7, 7): 1.2345}
    pct, basis = mvs._adjusted_pct_change(_q(date(2026, 7, 6), 20.0), _q(date(2026, 7, 7), 21.0), adj)
    assert basis == "adj_factor"
    assert pct == mvs._pct_change(20.0, 21.0)  # 因子恒定 → 与 raw 数学等价


def test_es2_missing_adj_falls_back_to_raw_with_basis_mark() -> None:
    pct, basis = mvs._adjusted_pct_change(_q(date(2026, 7, 6), 20.0), _q(date(2026, 7, 7), 21.0), {})
    assert basis == "raw_close"
    assert pct == mvs._pct_change(20.0, 21.0)


# ---- 级联:validate_one_impact 全链(ES-1 + ES-2 同证) ----------------------

def test_validate_one_impact_midnight_adjusted_end_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    trigger = date(2026, 7, 6)
    reaction_days = [date(2026, 7, 7), date(2026, 7, 8), date(2026, 7, 9), date(2026, 7, 10), date(2026, 7, 13), date(2026, 7, 14)]
    # 除权发生在 7/8(adj 1.0→2.0·close 腰斩);复权后收益应全为正(温和上行)
    closes = [20.4, 10.3, 10.4, 10.5, 10.6, 10.7]
    adj_map = {trigger: 1.0, reaction_days[0]: 1.0}
    adj_map.update({d: 2.0 for d in reaction_days[1:]})

    monkeypatch.setattr(mvs, "_quote_on_or_after", lambda ts, d: _q(trigger, 20.0))
    monkeypatch.setattr(mvs, "_quote_before", lambda ts, d: _q(date(2026, 7, 3), 19.5))
    monkeypatch.setattr(mvs, "_base_quote", lambda ts, d: _q(trigger, 20.0))
    monkeypatch.setattr(mvs, "_future_quotes", lambda ts, d, n: [_q(reaction_days[0], closes[0])])
    monkeypatch.setattr(
        mvs, "_quotes_on_or_after", lambda ts, d, n: [_q(day, close) for day, close in zip(reaction_days, closes)]
    )
    monkeypatch.setattr(mvs, "_avg_volume_before", lambda ts, d, days: 1000.0)
    monkeypatch.setattr(mvs, "_adj_factors_by_date", lambda ts, base_d, dates: adj_map)

    validation = mvs.validate_one_impact(
        {
            "id": 1,
            "event_id": "es-e2e",
            "ts_code": "000001.SZ",
            "event_time": datetime(2026, 7, 6, 0, 0),
            "impact_direction": "positive",
        }
    )

    assert validation["event_session"] == "after_close"
    assert validation["reaction_window_policy"] == "after_close_to_next_trade_date"
    assert validation["base_trade_date"] == "2026-07-06"
    assert validation["effective_trade_date"] == "2026-07-07"
    horizons = validation["horizons"]
    assert horizons["T+0"]["trade_date"] == "2026-07-07"  # 触发日不在反应窗
    # T+1 = 7/8 跨除权:raw 直比 20.0→10.3 = -48.5% 假负;复权 (10.3*2)/(20*1)-1 = +3%
    assert horizons["T+1"]["return_basis"] == "adj_factor"
    assert horizons["T+1"]["return_pct"] == 3.0
    assert all(h["return_pct"] > 0 for h in horizons.values() if h.get("available"))
    assert validation["verdict"] == "confirmed"
