"""RETURN-CONVENTION-UNIFY · forward_return helper 收敛(byte-等价)+ panel 契约不破(死链删后)。纯逻辑、无真库。"""
from __future__ import annotations

import pandas as pd
import pytest

from src.quant.data_adapter import forward_return, market_rows_to_panel

pytestmark = pytest.mark.unit


def _close() -> pd.DataFrame:
    return pd.DataFrame(
        {"A": [10.0, 11.0, 12.0, 13.0, 14.0], "B": [20.0, 19.0, 21.0, 22.0, 20.0]},
        index=pd.to_datetime(["2026-06-24", "2026-06-25", "2026-06-26", "2026-06-29", "2026-06-30"]),
    )


def test_forward_return_byte_equals_inline_formula():
    close = _close()
    for h in (1, 2, 3):
        # 三站点原式:factor_zoo `shift(-h)/close - 1`、market_load/compute `shift(-h)/close - 1.0`
        pd.testing.assert_frame_equal(forward_return(close, h), close.shift(-h) / close - 1.0)
        pd.testing.assert_frame_equal(forward_return(close, h), close.shift(-h) / close - 1)  # -1 int 同值


def test_forward_return_coerces_int_horizon():
    close = _close()
    pd.testing.assert_frame_equal(forward_return(close, 2), forward_return(close, 2.0))  # int() 归一


def test_market_rows_to_panel_keeps_returns_contract():
    # 死链删的是 market_load 内部 panel;data_adapter 的 returns 是测试钉住的契约字段 → 保留、不破。
    rows = [
        {"ts_code": "600000.SH", "trade_date": "2026-06-29", "close": 10.0, "open": 10.0, "high": 10.5, "low": 9.5, "vol": 100, "amount": 1000},
        {"ts_code": "600000.SH", "trade_date": "2026-06-30", "close": 11.0, "open": 10.0, "high": 11.5, "low": 10.0, "vol": 120, "amount": 1300},
    ]
    panel = market_rows_to_panel(rows)
    assert "returns" in panel  # 契约字段仍在
    assert panel["returns"].iloc[0].isna().all()  # 首行 pct_change NaN
    assert panel["returns"].iloc[1].notna().all()  # 次行有值(简单收益)
