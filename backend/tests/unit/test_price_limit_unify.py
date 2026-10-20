"""LIMIT-PCT-UNIFY C · 板档兜底 helper(分档/单位小数)+ 回测数据驱动(真实价优先·板档兜底)
+ 判定来源标注 + 新股首日不判封板。全部纯逻辑、无真库。
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

import src.services.market.price_limit as pl
import src.services.market.tradable_universe_service as tu
import src.services.stock.backtest_service as bt
import src.services.stock.quant_backtest_service as qbt

pytestmark = pytest.mark.unit


# ─────────────── helper:板档分档 ───────────────
def test_limit_pct_for_board_tiers():
    assert pl.limit_pct_for("600000.SH") == 0.10  # 沪主板
    assert pl.limit_pct_for("000001.SZ") == 0.10  # 深主板
    assert pl.limit_pct_for("002415.SZ") == 0.10  # 中小板
    assert pl.limit_pct_for("300750.SZ") == 0.20  # 创业板 300
    assert pl.limit_pct_for("301001.SZ") == 0.20  # 创业板 301
    assert pl.limit_pct_for("688981.SH") == 0.20  # 科创板
    assert pl.limit_pct_for("830799.BJ") == 0.30  # 北交所 8 开头
    assert pl.limit_pct_for("430047.BJ") == 0.30  # 北交所 4 开头
    assert pl.limit_pct_for("920001.BJ") == 0.30  # 北交所新主板码 920xxx


def test_limit_pct_for_st_priority():
    # ST 优先:名称含 ST → 5%,不论板块(即便创业板代码)
    assert pl.limit_pct_for("600000.SH", "*ST方案") == 0.05
    assert pl.limit_pct_for("300001.SZ", "ST某某") == 0.05
    assert pl.limit_pct_for("300001.SZ", "正常名") == 0.20  # 非 ST → 仍按板档


# ─────────────── helper:单位=小数(非百分点)+ 命中容差 ───────────────
def test_is_limit_up_by_pct_unit_is_fraction():
    # 输入是**小数**:0.098=0.10×0.98 恰命中主板阈值(等价旧 9.8%)
    assert pl.is_limit_up_by_pct(0.10, "600000.SH") is True
    assert pl.is_limit_up_by_pct(0.098, "600000.SH") is True  # 边界含
    assert pl.is_limit_up_by_pct(0.09, "600000.SH") is False  # 9% 非涨停
    # 科创 20%:10% 涨幅不算(需 ~19.6%)
    assert pl.is_limit_up_by_pct(0.10, "688981.SH") is False
    assert pl.is_limit_up_by_pct(0.20, "688981.SH") is True
    assert pl.is_limit_up_by_pct(None, "600000.SH") is False  # None 安全


def test_is_limit_down_by_pct():
    assert pl.is_limit_down_by_pct(-0.098, "600000.SH") is True
    assert pl.is_limit_down_by_pct(-0.05, "600000.SH") is False  # 主板 5% 跌幅非跌停
    assert pl.is_limit_down_by_pct(-0.05, "600000.SH", "*ST股") is True  # ST 5% → 命中


# ─────────────── backtest_service._limit_flags:数据驱动优先 + 兜底 + 来源标注 ───────────────
def test_limit_flags_data_driven_uses_real_price(monkeypatch):
    rows = [
        {"trade_date": "2026-06-30", "close": 11.0, "pct_chg": 10.0, "pre_close": 10.0},
        {"trade_date": "2026-07-01", "close": 9.0, "pct_chg": -10.0, "pre_close": 10.0},
    ]
    monkeypatch.setattr(bt, "fetch_all", lambda sql, params: [
        {"trade_date": "2026-06-30", "up_limit": 11.0, "down_limit": 9.0},  # close 11>=11 涨停
        {"trade_date": "2026-07-01", "up_limit": 9.9, "down_limit": 9.0},  # close 9<=9 跌停
    ])
    up, down, sources = bt._limit_flags(rows, "600000.SH", "平安")
    assert up == [True, False] and down == [False, True]  # 真实价·天然分档
    assert sources == ["limit_price", "limit_price"]


def test_limit_flags_board_tier_fallback_when_no_limit_row(monkeypatch):
    rows = [
        {"trade_date": "2026-06-30", "close": 11.0, "pct_chg": 10.0, "pre_close": 10.0},  # 板档兜底涨停
        {"trade_date": "2026-07-01", "close": 10.5, "pct_chg": 5.0, "pre_close": 10.0},  # 5% 非涨停
    ]
    monkeypatch.setattr(bt, "fetch_all", lambda sql, params: [])  # 无 limit 行 → 全兜底
    up, down, sources = bt._limit_flags(rows, "600000.SH", "平安")
    assert up == [True, False]
    assert sources == ["board_tier_fallback", "board_tier_fallback"]


def test_limit_flags_mixed_source(monkeypatch):
    rows = [
        {"trade_date": "2026-06-30", "close": 11.0, "pct_chg": 10.0, "pre_close": 10.0},
        {"trade_date": "2026-07-01", "close": 12.1, "pct_chg": 10.0, "pre_close": 11.0},
    ]
    monkeypatch.setattr(bt, "fetch_all", lambda sql, params: [
        {"trade_date": "2026-06-30", "up_limit": 11.0, "down_limit": 9.0},  # 仅首日有真实价
    ])
    up, _down, sources = bt._limit_flags(rows, "600000.SH", "平安")
    assert sources == ["limit_price", "board_tier_fallback"]  # 逐日标来源
    assert up == [True, True]  # 次日兜底:10% 命中主板


def test_run_execution_reports_limit_source():
    result = bt._run(
        "600000.SH",
        decisions=[1, 1, 0],
        closes=[10.0, 11.0, 12.0],
        dates=["2026-01-01", "2026-01-02", "2026-01-03"],
        limit_up=[False, False, False],
        limit_down=[False, False, False],
        limit_sources=["limit_price", "limit_price", "board_tier_fallback"],
    )
    assert result["execution"]["limit_source"] == {"limit_price": 2, "board_tier_fallback": 1, "bars": 3}


# ─────────────── tradable:新股首日/次新不判封板 ───────────────
def test_tradable_recent_ipo_not_flagged_limit_up():
    as_of = date(2026, 6, 30)
    row = {
        "ts_code": "301999.SZ", "as_of_date": as_of, "trade_date": as_of,
        "name": "次新股", "status": "L", "list_date": date(2026, 6, 28),  # 上市 2 天 → recent
        "avg_amount": 10000.0, "pct_chg": 44.0,  # 首日暴涨
    }
    out = tu.evaluate_tradable_status(row)
    assert out["is_recent_ipo"] is True
    assert out["is_limit_up"] is False and out["is_limit_down"] is False  # 新股不判封板


def test_tradable_limit_up_uses_board_tier():
    as_of = date(2026, 6, 30)
    base = {
        "ts_code": "688981.SH", "as_of_date": as_of, "trade_date": as_of,
        "name": "中芯国际", "status": "L", "list_date": date(2020, 7, 16),
        "avg_amount": 10000.0,
    }
    # 科创板 20% 板:10% 涨幅 **不算**涨停(旧一刀切 9.8% 会误判)
    assert tu.evaluate_tradable_status({**base, "pct_chg": 10.0})["is_limit_up"] is False
    assert tu.evaluate_tradable_status({**base, "pct_chg": 20.0})["is_limit_up"] is True


# ─────────────── quant panel:数据驱动 + 板档兜底(per-列阈值)+ limit_source ───────────────
def test_limit_flags_panel_data_driven_and_fallback():
    idx = pd.to_datetime(["2026-06-29", "2026-06-30"])
    close = pd.DataFrame({"600000.SH": [11.0, 12.0], "300001.SZ": [24.0, 25.0]}, index=idx)
    pct_chg = pd.DataFrame({"600000.SH": [10.0, 1.0], "300001.SZ": [20.0, 1.0]}, index=idx)
    # 真实 limit 价:仅 600000 首日 up_limit=11(命中);300001 全无 → 板档兜底(20%)
    limit_frames = {
        "up_limit": pd.DataFrame({"600000.SH": [11.0, float("nan")]}, index=idx),
        "down_limit": pd.DataFrame({"600000.SH": [9.9, float("nan")]}, index=idx),
    }
    name_map = {"600000.SH": "平安", "300001.SZ": "创业A"}
    up, _down, src = qbt._limit_flags_panel(close=close, pct_chg=pct_chg, limit_frames=limit_frames, name_map=name_map)
    assert bool(up.loc[idx[0], "600000.SH"]) is True  # 真实价 11>=11
    assert bool(up.loc[idx[0], "300001.SZ"]) is True  # 兜底 20% 板:20%>=19.6%
    assert bool(up.loc[idx[1], "300001.SZ"]) is False  # 1% 非涨停
    assert src == {"limit_price": 1, "board_tier_fallback": 3, "cells": 4}  # 1 格真实价、余兜底


def test_limit_frames_from_rows_pivots():
    rows = [
        {"ts_code": "600000.SH", "trade_date": "2026-06-30", "up_limit": 11.0, "down_limit": 9.0},
        {"ts_code": "300001.SZ", "trade_date": "2026-06-30", "up_limit": 30.0, "down_limit": 20.0},
    ]
    frames = qbt._limit_frames_from_rows(rows)
    assert frames["up_limit"].loc[date(2026, 6, 30), "600000.SH"] == 11.0
    assert frames["down_limit"].loc[date(2026, 6, 30), "300001.SZ"] == 20.0
