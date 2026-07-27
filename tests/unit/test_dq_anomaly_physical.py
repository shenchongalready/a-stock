"""DATA-SOURCE-STRATEGY-001 P1-a · DQ-001 物理约束 anomaly 维。

flag-only、admit + WARN、**正交 grade/status**、NULL skip、不改值。SQL 层经 mock fetch 旁路 → 断逻辑 +
样本透传防误绿 + 正交命门(anomaly 绝不进 status)+ NULL-skip by construction(谓词裸 <=0、不含 IS NULL)。
"""
from __future__ import annotations

from datetime import date

import pytest

import src.services.data_sync.data_quality_gate_service as gate
import src.services.ops.system_health_service as shs

pytestmark = pytest.mark.unit

_SPEC = {"table": "ts_daily_quotes", "date_col": "trade_date"}


# ───────────── gate: _assess_physical_anomaly ─────────────
def test_physical_anomaly_flags_violations_with_samples(monkeypatch):
    captured: list[str] = []

    def fake_fetch_all(sql, params):
        captured.append(str(sql))
        if "total_rows" in str(sql):  # count 查询
            return [{
                "total_rows": 3, "close_nonpositive": 1, "ohlc_inverted": 2,
                "open_nonpositive": 0, "high_nonpositive": 0, "low_nonpositive": 0,
                "vol_negative": 0, "amount_negative": 0,
            }]
        return [  # samples 查询
            {"label": "close_nonpositive", "ts_code": "000001.SZ", "trade_date": "2026-06-26", "value": "-1.5"},
            {"label": "ohlc_inverted", "ts_code": "600000.SH", "trade_date": "2026-06-26", "value": "9/10"},
        ]

    monkeypatch.setattr(gate, "fetch_all", fake_fetch_all)
    out = gate._assess_physical_anomaly("daily", _SPEC, latest=date(2026, 6, 26))

    assert out["count"] == 3
    assert out["by_column"] == {"close_nonpositive": 1, "ohlc_inverted": 2}  # 透传:只留非零列
    assert {"label": "close_nonpositive", "ts_code": "000001.SZ", "trade_date": "2026-06-26", "value": "-1.5"} in out["samples"]
    # NULL-skip by construction:谓词裸 `<= 0`/`< 0`(NULL→NULL→不计),不含 IS NULL(不把 NULL 当 anomaly)
    count_sql = next(s for s in captured if "total_rows" in s)
    assert "close <= 0" in count_sql and "high < low" in count_sql
    assert "IS NULL" not in count_sql


def test_physical_anomaly_clean_data_is_zero(monkeypatch):
    monkeypatch.setattr(gate, "fetch_all", lambda sql, params: [{"total_rows": 0}])
    out = gate._assess_physical_anomaly("daily", _SPEC, latest=date(2026, 6, 26))
    assert out == {"count": 0, "by_column": {}, "samples": []}


def test_physical_anomaly_no_bounds_or_no_latest_skips_query(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(gate, "fetch_all", lambda *a, **k: calls.update(n=calls["n"] + 1) or [])
    assert gate._assess_physical_anomaly("daily", _SPEC, latest=None)["count"] == 0  # latest None
    assert gate._assess_physical_anomaly("unknown_ds", _SPEC, latest=date(2026, 6, 26))["count"] == 0  # 无声明
    assert calls["n"] == 0  # 都不查


# ───────────── gate: 正交命门(anomaly 绝不进 status / save gate 路无 anomaly) ─────────────
def test_anomaly_is_orthogonal_to_status(monkeypatch):
    monkeypatch.setattr(gate, "table_exists", lambda t: True)
    monkeypatch.setattr(gate, "latest_table_date", lambda t, c: date(2026, 6, 26))
    monkeypatch.setattr(gate, "latest_open_trade_date", lambda d=None: date(2026, 6, 26))  # target=latest → fresh
    monkeypatch.setattr(gate, "_coverage_for_spec", lambda spec, *, target, required_window_days: {"ratio": 1.0, "missing_dates_sample": []})
    # P1-b 连带：daily 路现也调 _assess_limit_breach_anomaly → mock 掉(本测只验物理+正交、limit-breach 专测另文件)
    monkeypatch.setattr(gate, "_assess_limit_breach_anomaly", lambda spec, *, latest: {"count": 0, "by_column": {}, "samples": []})
    monkeypatch.setattr(gate, "_assess_physical_anomaly", lambda ds, spec, *, latest: {"count": 99, "by_column": {"close_nonpositive": 99}, "samples": []})

    with_anomaly = gate.assess_data_quality("daily", as_of=date(2026, 6, 26), check_anomaly=True)
    without = gate.assess_data_quality("daily", as_of=date(2026, 6, 26), check_anomaly=False)

    assert with_anomaly["status"] == without["status"] == "fresh"  # 命门:anomaly=99 不改 status
    assert with_anomaly["anomaly"]["count"] == 99  # check_anomaly=True 挂 flag
    assert "anomaly" not in without  # check_anomaly=False(save gate 路):零 anomaly 字段、零影响


# ───────────── system_health: _data_quality_signal anomaly → WARN(正交 freshness) ─────────────
def test_signal_anomaly_bumps_fresh_to_warn():
    sig = shs._data_quality_signal({"status": "fresh", "missing_count": 0, "stale_count": 0, "anomaly_count": 3}, [])
    assert sig["status"] == "WARN" and sig["anomaly_count"] == 3  # fresh + anomaly → WARN


def test_signal_anomaly_does_not_lower_critical():
    sig = shs._data_quality_signal({"status": "missing", "missing_count": 2, "stale_count": 0, "anomaly_count": 5}, [])
    assert sig["status"] == "CRITICAL"  # missing 的 CRITICAL 不被 anomaly 降


def test_signal_no_anomaly_unchanged():
    sig = shs._data_quality_signal({"status": "fresh", "missing_count": 0, "stale_count": 0, "anomaly_count": 0}, [])
    assert sig["status"] == "OK"  # anomaly=0:行为同前(零回归)
