"""DATA-SOURCE-STRATEGY-001 P1-b · 板块感知涨跌停越界 anomaly。

close 出 [down_limit, up_limit] = anomaly(ts_daily_limits JOIN、真实板块限价)。flag-only、正交 grade/status、
仅 daily、并进同一 verdict.anomaly。SQL 经 mock 旁路 → 断逻辑 + 样本透传 + skip by construction(INNER JOIN +
IS NOT NULL)+ merge + 正交命门。真全市场不过度 flag = Codex 真库门(合并前)。
"""
from __future__ import annotations

from datetime import date

import pytest

import src.services.data_sync.data_quality_gate_service as gate

pytestmark = pytest.mark.unit

_SPEC = {"table": "ts_daily_quotes", "date_col": "trade_date"}


def test_limit_breach_flags_out_of_range_with_samples(monkeypatch):
    captured: list[str] = []

    def fake_fetch_all(sql, params):
        captured.append(str(sql))
        if "total_rows" in str(sql):
            return [{"total_rows": 2, "close_above_up_limit": 1, "close_below_down_limit": 1}]
        return [
            {"label": "close_above_up_limit", "ts_code": "000001.SZ", "trade_date": "2026-06-26", "value": "11.0>10.0"},
            {"label": "close_below_down_limit", "ts_code": "600000.SH", "trade_date": "2026-06-26", "value": "8.0<9.0"},
        ]

    monkeypatch.setattr(gate, "fetch_all", fake_fetch_all)
    out = gate._assess_limit_breach_anomaly(_SPEC, latest=date(2026, 6, 26))

    assert out["count"] == 2
    assert out["by_column"] == {"close_above_up_limit": 1, "close_below_down_limit": 1}
    assert {"label": "close_above_up_limit", "ts_code": "000001.SZ", "trade_date": "2026-06-26", "value": "11.0>10.0"} in out["samples"]
    # skip by construction:INNER JOIN(无 limit 行=停牌/次新 自动不参与)+ IS NOT NULL(NULL limit skip);非 LEFT JOIN
    count_sql = next(s for s in captured if "total_rows" in s)
    assert "JOIN ts_daily_limits" in count_sql and "LEFT JOIN" not in count_sql
    assert "up_limit IS NOT NULL" in count_sql and "down_limit IS NOT NULL" in count_sql


def test_limit_breach_in_range_is_zero(monkeypatch):
    # 连板真极端(涨停)在 [down, up] 区间内 → total 0、不 flag
    monkeypatch.setattr(gate, "fetch_all", lambda sql, params: [{"total_rows": 0}])
    assert gate._assess_limit_breach_anomaly(_SPEC, latest=date(2026, 6, 26))["count"] == 0


def test_limit_breach_no_latest_skips_query(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(gate, "fetch_all", lambda *a, **k: calls.update(n=calls["n"] + 1) or [])
    assert gate._assess_limit_breach_anomaly(_SPEC, latest=None)["count"] == 0
    assert calls["n"] == 0


def test_merge_anomaly_unions_count_columns_samples():
    a = {"count": 2, "by_column": {"close_nonpositive": 2}, "samples": [{"label": "close_nonpositive"}]}
    b = {"count": 1, "by_column": {"close_above_up_limit": 1}, "samples": [{"label": "close_above_up_limit"}]}
    m = gate._merge_anomaly(a, b)
    assert m["count"] == 3
    assert m["by_column"] == {"close_nonpositive": 2, "close_above_up_limit": 1}  # label 互斥、并集
    assert len(m["samples"]) == 2


def test_daily_merges_physical_and_limit_breach_orthogonal(monkeypatch):
    monkeypatch.setattr(gate, "table_exists", lambda t: True)
    monkeypatch.setattr(gate, "latest_table_date", lambda t, c: date(2026, 6, 26))
    monkeypatch.setattr(gate, "latest_open_trade_date", lambda d=None: date(2026, 6, 26))
    monkeypatch.setattr(gate, "_coverage_for_spec", lambda spec, *, target, required_window_days: {"ratio": 1.0, "missing_dates_sample": []})
    monkeypatch.setattr(gate, "_assess_physical_anomaly", lambda ds, spec, *, latest: {"count": 1, "by_column": {"close_nonpositive": 1}, "samples": []})
    lb_calls = {"n": 0}

    def fake_lb(spec, *, latest):
        lb_calls["n"] += 1
        return {"count": 2, "by_column": {"close_above_up_limit": 2}, "samples": []}

    monkeypatch.setattr(gate, "_assess_limit_breach_anomaly", fake_lb)

    daily = gate.assess_data_quality("daily", as_of=date(2026, 6, 26), check_anomaly=True)
    assert daily["status"] == "fresh"  # 命门:物理+板块 anomaly 都不改 status
    assert daily["anomaly"]["count"] == 3  # 物理 1 + 板块 2 并入同一 verdict.anomaly
    assert daily["anomaly"]["by_column"] == {"close_nonpositive": 1, "close_above_up_limit": 2}
    assert lb_calls["n"] == 1  # daily → 调 limit-breach


def test_non_daily_dataset_skips_limit_breach(monkeypatch):
    # 板块感知仅 daily;daily_basic 等不调 limit-breach
    monkeypatch.setattr(gate, "table_exists", lambda t: True)
    monkeypatch.setattr(gate, "latest_table_date", lambda t, c: date(2026, 6, 26))
    monkeypatch.setattr(gate, "latest_open_trade_date", lambda d=None: date(2026, 6, 26))
    monkeypatch.setattr(gate, "_coverage_for_spec", lambda spec, *, target, required_window_days: {"ratio": 1.0, "missing_dates_sample": []})
    monkeypatch.setattr(gate, "_assess_physical_anomaly", lambda ds, spec, *, latest: {"count": 0, "by_column": {}, "samples": []})
    lb_calls = {"n": 0}
    monkeypatch.setattr(gate, "_assess_limit_breach_anomaly", lambda spec, *, latest: lb_calls.update(n=lb_calls["n"] + 1) or {"count": 9, "by_column": {}, "samples": []})

    basic = gate.assess_data_quality("daily_basic", as_of=date(2026, 6, 26), check_anomaly=True)
    assert lb_calls["n"] == 0  # 非 daily → 不调 limit-breach
    assert basic["anomaly"]["count"] == 0  # 仅物理(mock 0)
