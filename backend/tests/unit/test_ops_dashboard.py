"""task#17 第3批·ops — build_ops_dashboard 的形状 + 缓存接线**行为** test(替 test_task_infra 源串 golden)。

设计要点(见调研):
- _build_ops_dashboard_uncached 绝大多数段裹 _section(lambda,…default)→ except Exception 降级到 default 形状;
  哨兵(tests/unit/conftest.py)逼 DB 段触库 raise → _section 吞 → 降级。**故 DB 段一个都不用 mock。**
- 只 6 个入口在 _section 外(不 mock 会 raise 炸整个 build):config_service 3 个 + get_tushare_runtime_telemetry
  + cache_runtime_status + startup_runtime_status。
- use_cache=False 直绕 redis/get_or_set_json(L435 分支);use_cache=True 走 get_or_set_json(B test mock 它)。
- **防误绿命门**:_section 吞所有 Exception → 若只断顶层段齐,全降级也会"绿"。故 A 必断 3 路假数据
  (telemetry/cache_runtime/startup)**`is` 透传进结果** → 证函数真端到端跑通、非全 default。

真值/聚合"section 真读对表/数对"待 Codex real-DB 集成验(backlog)。
"""
from __future__ import annotations

import pytest

import src.services.ops.ops_monitoring_service as oms

pytestmark = pytest.mark.unit


def _mock_six_entrypoints(monkeypatch, *, telemetry, cache_runtime, startup):
    """mock _section 外的 6 个入口(不 mock 会在哨兵下 raise 炸 build)。"""
    monkeypatch.setattr(
        oms.config_service,
        "get_system_tushare_runtime_config",
        lambda: {"source": "system", "api_url": "http://x", "rate_per_minute": 500,
                 "min_interval_seconds": 0.12, "parallel_workers": 4},
    )
    monkeypatch.setattr(oms.config_service, "get_system_tushare_parallel_workers", lambda v: 4)
    monkeypatch.setattr(oms.config_service, "is_system_tushare_configured", lambda: True)
    monkeypatch.setattr(oms, "get_tushare_runtime_telemetry", lambda: telemetry)
    monkeypatch.setattr(oms, "cache_runtime_status", lambda: cache_runtime)
    monkeypatch.setattr(oms, "startup_runtime_status", lambda: startup)


# ── A:形状 + 透传行为 ───────────────────────────────────────────────────────
def test_build_ops_dashboard_returns_full_shape_and_passes_telemetry(monkeypatch):
    fake_tel = {"last_60s": {"estimated_rpm": 123.0}, "_marker": "TEL"}
    fake_cr = {"_marker": "CR"}
    fake_su = {"_marker": "SU"}
    _mock_six_entrypoints(monkeypatch, telemetry=fake_tel, cache_runtime=fake_cr, startup=fake_su)

    dash = oms.build_ops_dashboard(use_cache=False)  # 绕 redis;DB 段哨兵→_section→default

    # 顶层 16 段齐(_section 保证 DB 全挂也返回完整骨架)
    assert set(dash) >= {
        "generated_at", "window_hours", "cache_runtime", "startup_runtime", "tushare",
        "tasks", "worker", "sync", "sync_units", "market", "data_lag",
        "data_quality_gate", "events", "scheduler", "llm_cost", "system_health",
    }
    # 防误绿命门:3 路假数据 `is` 透传进结果 → 证真跑通、非全降级 default
    assert dash["tushare"]["telemetry"] is fake_tel
    assert dash["tushare"]["observed_rpm_last_60s"] == 123.0
    assert dash["tushare"]["utilization_pct_last_60s"] == round(123.0 / 500 * 100, 2)
    assert dash["cache_runtime"] is fake_cr
    assert dash["startup_runtime"] is fake_su
    # 降级段 default 子形状(契约的一部分;键齐对 real-empty 与 fallback 都成立)
    assert {"active", "status_counts", "recent"} <= set(dash["tasks"])
    assert {"rows", "stale_count", "fail_count"} <= set(dash["data_lag"])
    assert "plan" in dash["scheduler"]
    assert dash["window_hours"] == 24


def test_build_ops_dashboard_clamps_window_hours(monkeypatch):
    # bounded_hours = max(1, min(hours, 168))
    _mock_six_entrypoints(monkeypatch, telemetry={"last_60s": {}}, cache_runtime={}, startup={})
    assert oms.build_ops_dashboard(hours=9999, use_cache=False)["window_hours"] == 168
    assert oms.build_ops_dashboard(hours=0, use_cache=False)["window_hours"] == 1


# ── B:缓存 wiring ───────────────────────────────────────────────────────────
def test_build_ops_dashboard_caches_with_default_120s_ttl(monkeypatch):
    # OPS-PERF 2026-07-16 reversal: 15s get_or_set -> SWR manual get/set, env TTL default 120s
    cap: dict = {}

    class _Read:
        hit = False
        value = None
        error = None

    monkeypatch.delenv("OPS_DASHBOARD_CACHE_TTL_SECONDS", raising=False)
    monkeypatch.setattr(oms, "cache_get_json", lambda key: cap.setdefault("key", key) and _Read() or _Read())
    monkeypatch.setattr(oms, "cache_set_json", lambda key, value, *, ttl_seconds: cap.__setitem__("ttl", ttl_seconds) or True)
    monkeypatch.setattr(oms, "_build_ops_dashboard_uncached", lambda *, hours: {"_cached": True})

    out = oms.build_ops_dashboard(hours=24, use_cache=True)

    assert "ops_dashboard" in cap["key"]
    assert cap["ttl"] == 120
    assert out == {"_cached": True}
