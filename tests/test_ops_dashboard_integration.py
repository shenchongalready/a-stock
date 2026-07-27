"""task#17 backlog②(C 类)· ops dashboard + event_study **integration** test(真 PG+redis、marker integration)。

单测 test_ops_dashboard.py mock 数据源、只验形状骨架(_section 降级也"绿");此处对**真库**跑,补 C 类真值:
- build_ops_dashboard(use_cache=False) → 各走 _section 的 DB section **没降级**(无 "error" 键 = _section 没吞异常 =
  真库读成功)+ 真读出数据(非 fallback 空骨架);
- event_study get_event_study_stat_snapshot(force_refresh=True) → 绕缓存、真 ts_event_returns 聚合,验 live 模式 +
  5 维齐 + 真样本。

默认 addopts `-m 'not integration'` 自动排除 → 不在沙箱/-m unit 跑;Codex real-env `-m integration` 跑。
**section "error" 键 = _section 捕获了异常 = 降级 = 真库读失败**,正是本 integration 要抓的(单测 mock 够不到)。
数据阈值(market 有行、event 有样本)假设 staging 有生产规模数据;若某段 staging 确空,Codex 核后放宽对应断言。
"""
from __future__ import annotations

import pytest

import src.services.ops.ops_monitoring_service as oms
from src.services.event.event_study_snapshot_service import get_event_study_stat_snapshot

pytestmark = pytest.mark.integration

# 走 _section(降级会留 "error" 键)的 DB section
_DB_SECTIONS = [
    "tasks", "worker", "sync", "sync_units", "market", "data_lag",
    "data_quality_gate", "events", "scheduler", "llm_cost", "system_health",
]


def test_build_ops_dashboard_sections_do_not_degrade_on_real_db():
    dash = oms.build_ops_dashboard(use_cache=False)  # 真库、绕 redis 缓存(走 _build_ops_dashboard_uncached)

    # 顶层 16 段齐
    assert set(dash) >= set(_DB_SECTIONS) | {"tushare", "cache_runtime", "startup_runtime", "generated_at"}

    # 核心:每个 DB section 没降级(_section 没吞异常 → 无 "error" 键 → 真库读成功)
    degraded = {
        name: dash[name]["error"]
        for name in _DB_SECTIONS
        if isinstance(dash[name], dict) and "error" in dash[name]
    }
    assert degraded == {}, f"sections degraded (real-DB read failed): {degraded}"

    # 真读出数据(非 fallback 空骨架):market 段在有行情的库上必有边界 + 表行数
    assert dash["market"]["quote_max"] is not None, "market.quote_max 为空 → 没真读出行情边界"
    assert dash["market"]["table_counts"], "market.table_counts 空 → 没真读出表行数"
    # 非 _section 段也真填充(遥测/缓存运行态)
    assert dash["tushare"]["telemetry"] is not None
    assert isinstance(dash["cache_runtime"], dict) and "error" not in dash["cache_runtime"]


def test_event_study_snapshot_live_aggregate_on_real_db():
    snap = get_event_study_stat_snapshot(window_days=365, force_refresh=True)  # 绕缓存、真 ts_event_returns 聚合

    # 真跑 live 聚合(非 stale snapshot 回放)
    assert snap["query_mode"] == "event_study_live_aggregate"
    assert snap["snapshot"]["snapshot_hit"] is False
    # 5 维齐(overall + event_type/source/market_signal_source/announcement_type)
    assert set(snap["dimensions"]) >= {
        "overall", "event_type", "source", "market_signal_source", "announcement_type",
    }
    assert isinstance(snap["sample_count"], int)
    # 真读出数据:staging 有近 365 日事件回报 → 样本 > 0 + 源最新日有值
    assert snap["sample_count"] > 0, "ts_event_returns 近 365 日无样本 → 没真读出(若 staging 确无事件数据,Codex 核后放宽)"
    assert snap["source_latest_date"] is not None
