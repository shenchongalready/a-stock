"""OPS-PERF(2026-07-16):双端点性能——①strategy 首屏读现成 coverage snapshot(23.8ms·
原 27.63s 精确扫)·精确审计走既有异步 task;②dashboard TTL env 可配(默认 120s)+
stale-while-revalidate;③market 单次统计+data_lag 复用 latest(消 ts_daily_quotes 双扫);
④registry 依赖 Codex-Dev 未合·本车跳过。无真库无网。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

import src.services.data_sync.data_coverage_snapshot_service as snap
import src.services.ops.ops_monitoring_service as ops
from src.api.system_routes import data_sync_strategy

pytestmark = pytest.mark.unit


class _CacheRead:
    def __init__(self, hit, value=None):
        self.hit, self.value, self.error = hit, value, None


# ─────────────── ① strategy 首屏:peek 只读·绝不触发 27.6s 重算 ───────────────
def test_peek_never_triggers_expensive_refresh(monkeypatch):
    monkeypatch.setattr(snap, "cache_get_json", lambda key: _CacheRead(False))
    monkeypatch.setattr(snap, "_load_snapshot", lambda: None)
    monkeypatch.setattr(snap, "refresh_data_coverage_snapshot", lambda: pytest.fail("peek 绝不触发精确审计"))
    assert snap.peek_data_coverage_snapshot() is None  # 无 snapshot=None 诚实(非同步扫 27s)

    monkeypatch.setattr(snap, "_load_snapshot", lambda: {"generated_at": "2026-07-16T07:00:00+00:00"})
    assert snap.peek_data_coverage_snapshot()["generated_at"] == "2026-07-16T07:00:00+00:00"


def test_strategy_route_serves_snapshot_with_refresh_hint(monkeypatch):
    import src.api.system_routes as routes

    monkeypatch.setattr(routes, "peek_data_coverage_snapshot", lambda: {"generated_at": "2026-07-16T07:00:00+00:00", "datasets": []})
    out = data_sync_strategy(_=None)
    data = out["data"]
    assert data["audit_available"] is True and data["audit_source"] == "coverage_snapshot"
    assert data["audit_generated_at"] == "2026-07-16T07:00:00+00:00"
    assert data["refresh_hint"] == "POST /admin/data-sync/coverage-snapshot/async"  # FE-050 按钮指既有异步端点
    assert isinstance(data["policies"], list)


def test_strategy_route_honest_when_snapshot_missing(monkeypatch):
    import src.api.system_routes as routes

    monkeypatch.setattr(routes, "peek_data_coverage_snapshot", lambda: None)
    out = data_sync_strategy(_=None)
    assert out["data"]["audit"] is None and out["data"]["audit_available"] is False
    assert "trigger async refresh" in out["message"]  # 诚实提示·不同步扫


# ─────────────── ② dashboard:TTL env + SWR ───────────────
def test_dashboard_ttl_env_configurable(monkeypatch):
    monkeypatch.setenv("OPS_DASHBOARD_CACHE_TTL_SECONDS", "300")
    assert ops._dashboard_ttl_seconds() == 300
    monkeypatch.delenv("OPS_DASHBOARD_CACHE_TTL_SECONDS", raising=False)
    assert ops._dashboard_ttl_seconds() == 120  # 默认 120(原 15s 几乎恒撞冷)


def _wire_dashboard(monkeypatch, *, cached, refreshing=False):
    calls = {"threads": [], "uncached": 0, "set": []}

    def fake_get(key):
        if key.endswith(":refreshing"):
            return _CacheRead(refreshing)
        return _CacheRead(cached is not None, cached)

    monkeypatch.setattr(ops, "cache_get_json", fake_get)
    monkeypatch.setattr(ops, "cache_set_json", lambda key, value, *, ttl_seconds: calls["set"].append((key, ttl_seconds)) or True)
    monkeypatch.setattr(ops, "_build_ops_dashboard_uncached", lambda *, hours: calls.__setitem__("uncached", calls["uncached"] + 1) or {"generated_at": "new"})

    class FakeThread:
        def __init__(self, *, target, name, daemon):
            calls["threads"].append(name)
            self._target = target

        def start(self):
            pass  # 不真跑(踢出即证)

    monkeypatch.setattr(ops.threading, "Thread", FakeThread)
    return calls


def test_dashboard_swr_hit_returns_cache_and_kicks_background(monkeypatch):
    stale_at = (datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat()
    calls = _wire_dashboard(monkeypatch, cached={"generated_at": stale_at, "marker": "old"})
    out = ops.build_ops_dashboard(hours=24)
    assert out["marker"] == "old"  # ★命中返缓存(用户不等 7s)
    assert calls["threads"] == ["ops-dashboard-swr"]  # 踢后台重算
    assert calls["uncached"] == 0  # 前台零同步重算


def test_dashboard_swr_fresh_cache_does_not_kick(monkeypatch):
    fresh_at = datetime.now(timezone.utc).isoformat()
    calls = _wire_dashboard(monkeypatch, cached={"generated_at": fresh_at})
    ops.build_ops_dashboard(hours=24)
    assert not calls["threads"]  # age < stale_after(30s)不踢


def test_dashboard_swr_inflight_marker_dedupes(monkeypatch):
    stale_at = (datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat()
    calls = _wire_dashboard(monkeypatch, cached={"generated_at": stale_at}, refreshing=True)
    ops.build_ops_dashboard(hours=24)
    assert not calls["threads"]  # in-flight 标记在=不重复踢(防重算风暴)


def test_dashboard_cold_path_computes_and_caches(monkeypatch):
    monkeypatch.setenv("OPS_DASHBOARD_CACHE_TTL_SECONDS", "120")
    calls = _wire_dashboard(monkeypatch, cached=None)
    out = ops.build_ops_dashboard(hours=24)
    assert out["generated_at"] == "new" and calls["uncached"] == 1
    assert calls["set"] and calls["set"][0][1] == 120  # 冷路径同步算+按 env TTL 落缓存


# ─────────────── ③ market 单次统计 + data_lag 复用 ───────────────
# 沿革:B-P0-4(2026-07-16)冷重算收敛后 market 改单条打包(_fetch_market_bundle)、data_lag
# 改纯组装(_data_lag_summary_assemble·取值优先级 reuse>registry>MAX 批·缺口组集
# _dashboard_max_pairs)→ 靶随新结构改写;断言意图零变(单次统计/复用不重扫/registry 免 MAX)。
def test_market_bundle_single_query_and_quote_reuse(monkeypatch):
    captured: list[str] = []
    event_min = datetime(2020, 1, 4, tzinfo=timezone.utc)
    event_max = datetime(2026, 7, 12, tzinfo=timezone.utc)

    def fake_fetch_all(sql, params):
        captured.append(sql)
        return [
            {"section": "datasets", "ord": 1, "dataset": "daily", "earliest": date(2020, 1, 1), "latest": date(2026, 7, 15), "progress_rows": 9},
            {"section": "bounds", "ord": None, "table_name": "ts_daily_quotes", "earliest_d": date(2020, 1, 1), "latest_d": date(2026, 7, 15), "earliest_ts": None, "latest_ts": None},
            {"section": "bounds", "ord": None, "table_name": "ts_daily_basic", "earliest_d": date(2020, 1, 2), "latest_d": date(2026, 7, 14), "earliest_ts": None, "latest_ts": None},
            {"section": "bounds", "ord": None, "table_name": "ts_stock_fund_flows", "earliest_d": date(2020, 1, 3), "latest_d": date(2026, 7, 13), "earliest_ts": None, "latest_ts": None},
            {"section": "bounds", "ord": None, "table_name": "ts_event_returns", "earliest_d": None, "latest_d": None, "earliest_ts": event_min, "latest_ts": event_max},
            {"section": "estimate", "ord": None, "table_name": "ts_daily_quotes", "rows_est": 7},
            {"section": "estimate", "ord": None, "table_name": "ts_daily_basic", "rows_est": 11},
            {"section": "estimate", "ord": None, "table_name": "ts_stock_fund_flows", "rows_est": 13},
            {"section": "estimate", "ord": None, "table_name": "ts_event_returns", "rows_est": 17},
        ]

    monkeypatch.setattr(ops, "fetch_all", fake_fetch_all)
    existing = {t for t, _ in ops._MARKET_BOUNDARY_TABLES}
    bundle = ops._fetch_market_bundle(existing)
    out = ops._market_boundary_from_bundle(bundle, existing)
    assert len(captured) == 1  # ★原 1+4×fast_table_summary(~21 条)→ 单条打包
    assert "timescaledb_information.chunks" in captured[0]  # estimate 目录批并入同条
    assert "data_coverage_summary_state" in captured[0]
    assert out["quote_min"] == date(2020, 1, 1) and out["quote_max"] == date(2026, 7, 15)  # 首项复用(消双扫意图不变)
    assert out["datasets"] == [{
        "dataset": "daily",
        "earliest": date(2020, 1, 1),
        "latest": date(2026, 7, 15),
        "progress_rows": 9,
    }]
    assert out["table_counts"] == [
        {"table_name": "ts_daily_quotes", "earliest": date(2020, 1, 1), "latest": date(2026, 7, 15), "rows": 7, "row_count_estimated": True},
        {"table_name": "ts_daily_basic", "earliest": date(2020, 1, 2), "latest": date(2026, 7, 14), "rows": 11, "row_count_estimated": True},
        {"table_name": "ts_stock_fund_flows", "earliest": date(2020, 1, 3), "latest": date(2026, 7, 13), "rows": 13, "row_count_estimated": True},
        {"table_name": "ts_event_returns", "earliest": event_min, "latest": event_max, "rows": 17, "row_count_estimated": True},
    ]


def test_data_lag_reuses_market_latest():
    reuse = {"ts_daily_quotes": date(2026, 7, 15), "ts_daily_basic": date(2026, 7, 15)}
    out = ops._data_lag_summary_assemble(
        target=date(2026, 7, 15),
        registry_latest={},
        reuse=reuse,
        max_map={"ts_dragon_tiger_details": date(2026, 7, 14)},
        existing={"ts_daily_quotes", "ts_daily_basic", "ts_dragon_tiger_details"},
    )
    assert any(r["table"] == "ts_daily_quotes" and r["latest"] == "2026-07-15" for r in out["rows"])  # ★复用值
    dt_row = next(r for r in out["rows"] if r["dataset"] == "dragon_tiger_details")
    assert dt_row["latest"] == "2026-07-14"  # 未覆盖表走 MAX 批值(复用是加速非裁剪)


def test_data_lag_registry_replaces_big_table_max():
    # ④registry 命中的 trade 数据集免大表 MAX(不进缺口组);None 数据集诚实回退(进组)
    existing = {"ts_daily_quotes", "ts_adj_factors", "ts_dragon_tiger_details"}
    registry = {"adj_factors": date(2026, 7, 15), "daily": None}
    pairs = ops._dashboard_max_pairs(existing, {}, registry, [])
    assert "ts_adj_factors" not in pairs  # ★registry 命中=免大表 MAX
    assert pairs.get("ts_daily_quotes") == "trade_date"  # registry None(部分 registry 不当完整)→ 回退 MAX
    out = ops._data_lag_summary_assemble(
        target=date(2026, 7, 15),
        registry_latest=registry,
        reuse={},
        max_map={"ts_daily_quotes": date(2026, 7, 14)},
        existing=existing,
    )
    adj_row = next(r for r in out["rows"] if r["dataset"] == "adj_factors")
    assert adj_row["latest"] == "2026-07-15"  # 值取自 registry
