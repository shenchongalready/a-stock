"""DATA-SOURCE-STRATEGY-001 P0 · 源级 health 接 system_health 告警分类。

抓取源天生比 DB/worker 易瞬断 → 防刷屏映射:FAIL 持续 down ≥ 阈值(默认 48h)→ CRITICAL;
FAIL 短时/时长未知 或 SLOW → WARN(degraded);OK/DISABLED → 不计;读失败 → WARN(不静默绿)。
CRITICAL 的刷屏由既有 emit transition/sustained 去重处理(本测不重验)。

透传防误绿(套 ops 批 is 纪律):断罐头源 key 真流入 sustained_down/degraded、非空/默认。
"""
from __future__ import annotations

import pytest

import src.services.ops.system_health_service as shs

pytestmark = pytest.mark.unit


def _health(*rows):
    return {"results": list(rows), "summary": {}}


def _src(key, status, *, checked_at=None, last_success_at=None):
    return {"source_key": key, "status": status, "checked_at": checked_at, "last_success_at": last_success_at}


def test_all_ok_is_ok():
    sig = shs._source_health_signal(_health(_src("tushare", "OK"), _src("eastmoney", "OK")), [])
    assert sig["status"] == "OK"
    assert sig["sustained_down"] == [] and sig["degraded"] == []


def test_recent_fail_or_slow_is_warn_degraded():
    health = _health(
        _src("eastmoney", "FAIL", checked_at="2026-06-30T06:00:00", last_success_at="2026-06-29T06:00:00"),  # 24h < 48h
        _src("ths", "SLOW"),
    )
    sig = shs._source_health_signal(health, [])
    assert sig["status"] == "WARN"
    assert sig["degraded"] == ["eastmoney", "ths"]  # 透传:罐头源 key 流入 degraded
    assert sig["sustained_down"] == []


def test_sustained_down_is_critical():
    health = _health(
        _src("cninfo", "FAIL", checked_at="2026-06-30T06:00:00", last_success_at="2026-06-27T06:00:00"),  # 72h ≥ 48h
        _src("eastmoney", "FAIL", checked_at="2026-06-30T06:00:00", last_success_at="2026-06-29T06:00:00"),  # 24h degraded
    )
    reasons: list[str] = []
    sig = shs._source_health_signal(health, reasons)
    assert sig["status"] == "CRITICAL"
    assert sig["sustained_down"] == ["cninfo"]  # 透传防误绿:确切源 key、非空/默认
    assert sig["degraded"] == ["eastmoney"]
    assert any("sustained_down" in r for r in reasons)


def test_fail_unknown_last_success_is_warn_not_critical():
    # last_success_at None → 时长未知 → 保守 WARN(别因新源/缺数据误升 CRITICAL)
    sig = shs._source_health_signal(
        _health(_src("gdelt", "FAIL", checked_at="2026-06-30T06:00:00", last_success_at=None)), []
    )
    assert sig["status"] == "WARN"
    assert sig["degraded"] == ["gdelt"] and sig["sustained_down"] == []


def test_read_failure_degrades_to_warn_not_green():
    # 防误绿:health None(list_health 读失败)→ WARN、非 OK
    sig = shs._source_health_signal(None, [])
    assert sig["status"] == "WARN"
    assert sig["source_status"] == "UNKNOWN"


def test_classify_wires_source_health_and_max_status(monkeypatch):
    # 集成:patch _read_source_health → sustained-down → classify 挂上信号 + 整体升 CRITICAL(_max_status)
    health = _health(_src("cninfo", "FAIL", checked_at="2026-06-30T06:00:00", last_success_at="2026-06-25T06:00:00"))
    monkeypatch.setattr(shs, "_read_source_health", lambda: health)
    out = shs.classify_system_health({"generated_at": "2026-06-30T06:00:00"})  # 空 dashboard:其它信号降级 WARN/unknown
    assert out["signals"]["source_health"]["status"] == "CRITICAL"
    assert out["signals"]["source_health"]["sustained_down"] == ["cninfo"]  # 透传
    assert out["status"] == "CRITICAL"  # source_health CRITICAL → 整体 CRITICAL


def test_classify_source_health_ok_does_not_force_critical(monkeypatch):
    # 源全 OK → source_health 信号 OK、不无端拉高(防全降级误绿的反向:OK 真是 OK)
    monkeypatch.setattr(shs, "_read_source_health", lambda: _health(_src("tushare", "OK")))
    out = shs.classify_system_health({"generated_at": "2026-06-30T06:00:00"})
    assert out["signals"]["source_health"]["status"] == "OK"
