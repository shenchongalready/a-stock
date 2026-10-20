"""B-P1-8 接线面:HTTP 中间件 route template 归一/postgres 中央钩(累加+慢 SQL 日志带
上下文)/cache hit·miss/worker 外层终态分类/llm latency_agg 臂/ops metrics 段 shape。
worker 钩=★只外层(Phase B handler 内部 checkpoint 归 Codex-Dev·分工界注释钉)。无真库无网。"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta

import pytest

import src.infrastructure.metrics as metrics

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fresh_registry(monkeypatch):
    reg = metrics.MetricsRegistry(role="test")
    monkeypatch.setattr(metrics, "_REGISTRY", reg)
    yield reg


# ─────────────── postgres 中央钩:累加+慢 SQL 日志 ───────────────
def test_postgres_hook_accumulates_and_logs_slow_sql(monkeypatch, caplog):
    import src.infrastructure.postgres as pg

    class FakeSession:
        def execute(self, *a, **k):
            class R:
                def mappings(self):
                    return self

                def all(self):
                    return []

            return R()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    from contextlib import contextmanager

    @contextmanager
    def fake_scope():
        yield FakeSession()

    monkeypatch.setattr(pg, "session_scope", fake_scope)
    monkeypatch.setenv("OBS_SLOW_SQL_MS", "0")  # 任何查询都算慢=测日志路径
    token = metrics.begin_observation("http", "GET /news")
    with caplog.at_level("WARNING", logger="src.infrastructure.postgres"):
        pg.fetch_all("SELECT 1\n  FROM x")
    ctx = metrics.end_observation(token)
    assert ctx["db_queries"] == 1 and ctx["db_time_ms"] > 0  # ★中央钩累加(不逐调用点插桩)
    assert any("slow sql" in r.message and "GET /news" in r.message for r in caplog.records)  # ★慢 SQL 带 route 上下文
    assert any("SELECT 1 FROM x" in r.message for r in caplog.records)  # SQL 压平单行截断


def test_cache_lookup_records_hit_miss(monkeypatch):
    import src.infrastructure.cache as cache

    class FakeRedis:
        def get(self, key):
            return '{"a":1}' if key == "hit_key" else None

    monkeypatch.setattr(cache, "_redis_client", lambda: FakeRedis())
    token = metrics.begin_observation("http", "r")
    cache.get_json("hit_key")
    cache.get_json("miss_key")
    ctx = metrics.end_observation(token)
    assert ctx["cache_hits"] == 1 and ctx["cache_misses"] == 1
    counts = {tuple(e["labels"]): e["value"] for e in metrics.get_registry().snapshot()["counters"]["cache_lookups"]}
    assert counts[("hit",)] == 1 and counts[("miss",)] == 1


# ─────────────── worker 外层:终态分类+queue delay(不碰 handler 内部) ───────────────
def test_task_outcome_classification_and_queue_delay():
    import src.workers.tasks as wt

    scheduled = datetime(2026, 7, 16, 21, 0, tzinfo=timezone.utc)
    wt._observe_task_outcome("alert", 1234.5, {
        "status": "failed", "error_code": "TimeoutError",
        "scheduled_at": scheduled, "started_at": scheduled + timedelta(seconds=2),
    })
    wt._observe_task_outcome("alert", 10.0, {"status": "cancelled", "error_code": None})
    wt._observe_task_outcome("alert", 5.0, None)  # run_task_inline raise=无终态行 → crashed
    snap = metrics.get_registry().snapshot()
    outcomes = {tuple(e["labels"]): e["value"] for e in snap["counters"]["task_outcomes"]}
    assert outcomes[("alert", "failed")] == 1 and outcomes[("alert", "cancelled")] == 1 and outcomes[("alert", "crashed")] == 1
    assert {tuple(e["labels"]): e["value"] for e in snap["counters"]["task_timeouts"]}[("alert",)] == 1
    assert {tuple(e["labels"]): e["value"] for e in snap["counters"]["task_cancels"]}[("alert",)] == 1
    delay = snap["histograms"]["task_queue_delay_ms"][0]
    assert delay["labels"] == ["alert"] and delay["count"] == 1  # scheduled→started=2000ms 进直方图
    assert snap["histograms"]["task_duration_ms"][0]["count"] == 3


def test_task_queue_delay_skips_non_datetime():
    import src.workers.tasks as wt

    wt._observe_task_outcome("ingest", 1.0, {"status": "succeeded", "scheduled_at": "2026-07-16", "started_at": "2026-07-16"})
    snap = metrics.get_registry().snapshot()
    assert "task_queue_delay_ms" not in snap["histograms"]  # 字符串形不猜格式=诚实不计


# ─────────────── provider 外呼:per-host+DNS/TTFB 如实缺 ───────────────
def test_http_client_records_per_host(monkeypatch):
    from src.infrastructure.http_client import HttpClient, HttpResponse

    client = HttpClient()
    monkeypatch.setattr(
        client, "_dispatch_once",
        lambda *a, **k: HttpResponse(status_code=200, headers={}, content=b"{}"),
    )
    client.request("GET", "https://push2.eastmoney.com/api/qt?x=1")
    snap = metrics.get_registry().snapshot()
    hist = snap["histograms"]["provider_request_duration_ms"][0]
    assert hist["labels"] == ["push2.eastmoney.com"] and hist["count"] == 1  # host 非全 URL(基数有界)
    counts = {tuple(e["labels"]): e["value"] for e in snap["counters"]["provider_requests"]}
    assert counts[("push2.eastmoney.com", "ok")] == 1


def test_http_client_records_error_outcome(monkeypatch):
    from src.infrastructure.http_client import HttpClient, HttpClientError

    client = HttpClient()

    def boom(*a, **k):
        raise HttpClientError("connect fail")

    monkeypatch.setattr(client, "_dispatch_once", boom)
    with pytest.raises(HttpClientError):
        client.request("GET", "https://qt.gtimg.cn/q=sh600000", retries=0)
    counts = {tuple(e["labels"]): e["value"] for e in metrics.get_registry().snapshot()["counters"]["provider_requests"]}
    assert counts[("qt.gtimg.cn", "error")] == 1


# ─────────────── llm latency_agg 臂(①d·不重复采) ───────────────
def test_llm_latency_agg_arm_and_extraction(monkeypatch):
    import src.infrastructure.llm_usage_meter as meter

    captured: dict = {}
    monkeypatch.setattr(
        meter, "fetch_all",
        lambda sql, params=None: captured.update(sql=sql) or [
            {"section": "latency_agg", "ord": 1, "feature": "premarket_summary", "call_count": 12,
             "lat_p50": 800.0, "lat_p95": 2100.5, "lat_p99": 3000.0},
        ],
    )
    summary, counts, latency = meter.llm_usage_budget_summary_with_rawcap(hours=24, include_latency_agg=True)
    sql = captured["sql"]
    assert "percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms)" in sql  # 读已有 latency·不重复采
    assert "'latency_agg'" in sql and "GROUP BY task_type" in sql
    assert latency == [{"task_type": "premarket_summary", "count": 12, "p50_ms": 800.0, "p95_ms": 2100.5, "p99_ms": 3000.0}]
    assert summary["today"]["call_count"] == 0  # latency 行不泄漏 summary(shape 零变)

    monkeypatch.setattr(meter, "fetch_all", lambda sql, params=None: captured.update(plain_sql=sql) or [])
    meter.llm_usage_budget_summary(hours=24)
    assert "'latency_agg'" not in captured["plain_sql"] and "'rawcap'" not in captured["plain_sql"]  # 原形零变


# ─────────────── ops metrics 段 shape ───────────────
def test_metrics_section_shape_and_honest_notes(monkeypatch):
    import src.services.ops.ops_monitoring_service as ops

    reg = metrics.get_registry()
    reg.histogram_observe("http_request_duration_ms", ("/news", "GET"), 14.0)
    reg.counter_inc("http_responses", ("/news", "2xx"))
    reg.histogram_observe("task_duration_ms", ("alert",), 300.0)
    reg.histogram_observe("provider_request_duration_ms", ("push2.eastmoney.com",), 55.0)
    reg.counter_inc("cache_lookups", ("hit",), by=3)
    reg.counter_inc("cache_lookups", ("miss",))
    monkeypatch.setattr(metrics, "read_all_snapshots", lambda: [reg.snapshot()])
    monkeypatch.setattr("src.infrastructure.metrics.read_all_snapshots", lambda: [reg.snapshot()])

    out = ops._metrics_section([{"task_type": "stock_analysis", "count": 3, "p50_ms": 900.0, "p95_ms": 2000.0, "p99_ms": 2500.0}])
    assert "重启清零" in out["scope_note"]  # ★诚实标注恒带(不伪装持久时序)
    route = out["http"]["routes"][0]
    assert route["route"] == "/news" and route["method"] == "GET" and route["statuses"] == {"2xx": 1}
    assert route["p95_ms"] is not None
    assert out["worker"]["queues"][0]["queue"] == "alert"
    assert out["providers"]["hosts"][0]["host"] == "push2.eastmoney.com"
    assert "不可得" in out["providers"]["segment_note"]  # DNS/TTFB 如实标
    assert out["cache"] == {"hits": 3, "misses": 1, "hit_rate": 0.75}
    assert out["llm"]["task_types"][0]["task_type"] == "stock_analysis"


def test_metrics_section_empty_snapshots_honest(monkeypatch):
    import src.services.ops.ops_monitoring_service as ops

    monkeypatch.setattr("src.infrastructure.metrics.read_all_snapshots", lambda: [])
    out = ops._metrics_section(None)
    assert out["http"]["routes"] == [] and out["processes"] == []
    assert "no process snapshots" in out["note"]  # 空态诚实(Redis 挂/首 flush 未到)


# ─────────────── actor 级 smoke(热修车惯例:名字必须真解析·防 rebase 静默丢 import) ───────────────
def test_run_task_actor_smoke_no_nameerror(monkeypatch):
    """真调 _run_task_actor 本体(mock 掉 run_task_inline/heartbeat/flush)——
    Phase B 并线曾把 `import time` 从头部拿走·本钩用 time.perf_counter=rebase 静默
    NameError(adj-t0 同型·ff 前拦住);本测触函数体每一行的名字解析。"""
    import src.workers.tasks as wt

    monkeypatch.setattr(wt, "record_worker_heartbeat", lambda **kw: None)
    monkeypatch.setattr(wt, "run_task_inline", lambda task_id: {"status": "succeeded", "error_code": None})
    monkeypatch.setattr("src.infrastructure.metrics.init_metrics", lambda role: None)  # 不起 flush 线程
    wt._run_task_actor(123, "alert")
    snap = metrics.get_registry().snapshot()
    assert snap["histograms"]["task_duration_ms"][0]["labels"] == ["alert"]  # 外层计时真走通
    outcomes = {tuple(e["labels"]): e["value"] for e in snap["counters"]["task_outcomes"]}
    assert outcomes[("alert", "succeeded")] == 1
