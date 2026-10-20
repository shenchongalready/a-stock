"""task#17 第3批·factor/news — get_factor_history_summary 返回形状**行为** test。

替 test_task_infra 的 source/query_version + per-factor market_percentile/own_history/effectiveness 源串 golden。
强化:装配体真把 5-6 个 helper 输出映射进 per-factor 子 dict(罐头值透传防误绿,非仅 key 存在)。

结构(见调研):服务**无 _section 降级、无外呼**,数据全走 keyword-only helper → 哨兵下未 mock 即 raise,
故必须显式 mock 全数据层。安全边界(daily not in source、因子回填禁碰财报表)留 test_task_infra 源串
(行为 test 够不到 absence)。
"""
from __future__ import annotations

from datetime import date

import pytest

import src.services.factor.factor_history_summary_service as fhs

pytestmark = pytest.mark.unit


def _mock_helpers(monkeypatch):
    # 全 keyword-only(签名从装配体 L56-128 核实);罐头值带 _m 标记 → 透传可断
    monkeypatch.setattr(fhs, "_latest_factor_date", lambda code, *, as_of, factors: date(2026, 6, 26))
    monkeypatch.setattr(
        fhs,
        "_current_factor_rows",
        lambda code, *, factor_date, factors: [
            {"factor_name": "momentum_20d", "factor_value": 1.2, "factor_date": factor_date, "metadata": {"version": "v1"}}
        ],
    )
    monkeypatch.setattr(
        fhs, "_market_percentiles",
        lambda *, factor_date, current_by_factor: {"momentum_20d": {"percentile": 0.91, "sample_count": 7}},
    )
    monkeypatch.setattr(
        fhs, "_own_history_stats",
        lambda *, ts_code, latest_date, windows, current_by_factor: {("momentum_20d", 365): {"_m": "OH"}},
    )
    monkeypatch.setattr(fhs, "_prefetch_effectiveness_rows", lambda **k: {})
    monkeypatch.setattr(fhs, "_factor_effectiveness", lambda **k: {"_m": "EFF", "window": k["window_days"]})


def test_summary_shape_and_passthrough(monkeypatch):
    _mock_helpers(monkeypatch)

    out = fhs.get_factor_history_summary(ts_code="000001.sz", factors=["momentum_20d"], windows=(365,))

    # 常量(替 L820/821):字面量,改常量即红
    assert out["source"] == "factor_history_asof"
    assert out["query_version"] == "factor_history_summary_v1"
    # 顶层形状
    assert {"ts_code", "latest_factor_date", "factors", "summary", "factor_count"} <= set(out)
    # per-factor 三键(替 L826-828)
    item = out["factors"][0]
    assert {"market_percentile", "own_history", "effectiveness"} <= set(item)
    # 透传防误绿:罐头值真流入(市场分位/自身历史/有效性各一路、非仅 key 存在)
    assert item["market_percentile"] == 0.91
    assert item["own_history"]["365d"] == {"_m": "OH"}
    assert item["effectiveness"]["365d"]["_m"] == "EFF"
    # summary 形状
    assert {"available_count", "missing_factors", "confidence"} <= set(out["summary"])
    assert out["summary"]["available_count"] == 1


def test_summary_empty_path_when_no_asof_rows(monkeypatch):
    # 无 factor_history_asof rows → _empty_summary(廉价边界,只 mock 1 helper)
    monkeypatch.setattr(fhs, "_latest_factor_date", lambda code, *, as_of, factors: None)

    out = fhs.get_factor_history_summary(ts_code="000001.sz", factors=["momentum_20d"])

    assert out["latest_factor_date"] is None
    assert out["factors"] == []
    assert out["summary"]["available_count"] == 0
    assert out["summary"]["reason"] == "no factor_history_asof rows"
