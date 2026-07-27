"""MOOTDX-PCTCHG(2026-07-15):mootdx fallback 日线 pct_chg 推导——通达信只 OHLCV
(pre_close/pct_chg 恒 None)→ 写 ts_daily_quotes 缺 pct_chg → 回测退 raw close 失真。
修法:pre_close[i]=close[i-1]·pct_chg[i]=(close[i]-close[i-1])/close[i-1]×100(raw-derived
口径·除权日仍失真·source=MOOTDX_SOURCE 可辨);首根 None;只日线推导。无网(fake client)。"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from src.repositories.mootdx_provider import MOOTDX_SOURCE, MootdxProvider

pytestmark = pytest.mark.unit


class _FakeClient:
    def __init__(self, frame: pd.DataFrame) -> None:
        self._frame = frame

    def bars(self, *, symbol: str, frequency: str, offset: int):
        return self._frame

    def close(self) -> None:
        pass


def _provider(frame: pd.DataFrame) -> MootdxProvider:
    return MootdxProvider(timeout_seconds=1, quotes_factory=lambda **_kw: _FakeClient(frame))


_DAILY = pd.DataFrame(
    [
        {"datetime": "2026-07-13", "open": "9.90", "high": "10.10", "low": "9.80", "close": "10.00", "vol": "1000", "amount": "9990"},
        {"datetime": "2026-07-14", "open": "10.00", "high": "10.60", "low": "10.00", "close": "10.50", "vol": "1100", "amount": "11300"},
        {"datetime": "2026-07-15", "open": "10.50", "high": "10.55", "low": "10.20", "close": "10.29", "vol": "900", "amount": "9400"},
    ]
)


def test_daily_pct_chg_derived_from_prev_close_and_first_bar_none():
    rows = _provider(_DAILY).fetch_bars("000001.SZ", frequency="1d", limit=10)
    by_date = {row["trade_date"]: row for row in rows}
    first = by_date[date(2026, 7, 13)]
    assert first["pct_chg"] is None and first["pre_close"] is None  # 序列首根无前值→诚实缺失
    second = by_date[date(2026, 7, 14)]
    assert second["pre_close"] == Decimal("10.00")
    assert second["pct_chg"] == Decimal("5.0000")  # (10.50-10)/10×100
    third = by_date[date(2026, 7, 15)]
    assert third["pre_close"] == Decimal("10.50")
    assert third["pct_chg"] == Decimal("-2.0000")  # (10.29-10.50)/10.50×100
    assert all(row["source"] == MOOTDX_SOURCE for row in rows)  # 口径标记:下游可辨 raw-derived


def test_unordered_frame_derives_by_trade_date_not_frame_order():
    shuffled = pd.DataFrame(list(_DAILY.to_dict("records")[::-1]))  # 倒序喂入
    rows = _provider(shuffled).fetch_bars("000001.SZ", frequency="1d", limit=10)
    by_date = {row["trade_date"]: row for row in rows}
    assert by_date[date(2026, 7, 14)]["pct_chg"] == Decimal("5.0000")  # 按 trade_date 排序取相邻
    assert by_date[date(2026, 7, 13)]["pct_chg"] is None


def test_minute_bars_do_not_derive_pct_chg():
    frame = pd.DataFrame(
        [
            {"datetime": "2026-07-15 09:31", "open": "10.00", "high": "10.20", "low": "9.90", "close": "10.10", "vol": "1000", "amount": "10100"},
            {"datetime": "2026-07-15 09:32", "open": "10.10", "high": "10.40", "low": "10.00", "close": "10.35", "vol": "1200", "amount": "12420"},
        ]
    )
    rows = _provider(frame).fetch_bars("000001.SZ", frequency="1m", limit=10)
    assert all(row["pct_chg"] is None and row["pre_close"] is None for row in rows)  # 分钟无日涨跌幅语义


def test_daily_quotes_window_first_row_still_has_pct_chg():
    # 推导在窗口过滤前的完整序列上做:start_date 切掉 7-13 后,7-14 行仍有 pct_chg(前值在完整序列)
    rows = _provider(_DAILY).fetch_daily_quotes("000001.SZ", start_date=date(2026, 7, 14))
    assert [row["trade_date"] for row in rows] == [date(2026, 7, 14), date(2026, 7, 15)]
    assert rows[0]["pct_chg"] == Decimal("5.0000")


def test_existing_values_not_overwritten():
    # 防御:未来源若带值(全列齐)只补缺不覆盖;pandas 混列 NaN 形不真实(通达信整列无 pct 键)
    frame = pd.DataFrame(
        [
            {"datetime": "2026-07-13", "close": "10.00", "pct_chg": "9.99", "pre_close": "9.09"},
            {"datetime": "2026-07-14", "close": "10.50", "pct_chg": "1.11", "pre_close": "2.22"},
        ]
    )
    rows = _provider(frame).fetch_bars("000001.SZ", frequency="1d", limit=10)
    by_date = {row["trade_date"]: row for row in rows}
    assert by_date[date(2026, 7, 13)]["pct_chg"] == Decimal("9.99")
    assert by_date[date(2026, 7, 14)]["pct_chg"] == Decimal("1.11") and by_date[date(2026, 7, 14)]["pre_close"] == Decimal("2.22")


def test_zero_prev_close_skips_pct_but_links_pre_close():
    frame = pd.DataFrame(
        [
            {"datetime": "2026-07-14", "close": "0"},
            {"datetime": "2026-07-15", "close": "10.29"},
        ]
    )
    rows = _provider(frame).fetch_bars("000001.SZ", frequency="1d", limit=10)
    by_date = {row["trade_date"]: row for row in rows}
    assert by_date[date(2026, 7, 15)]["pct_chg"] is None  # 前收 0 → 跳过(防除零)
    assert by_date[date(2026, 7, 15)]["pre_close"] == Decimal("0")  # pre_close 仍链(诚实转录)
