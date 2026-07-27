"""B-P1-8(2026-07-16):统一 HTTP/SQL/上游分段指标——轻量进程内注册表(无 Prometheus/
OTel)+contextvar 累加器+周期 flush Redis 快照+ops metrics 段。★纪律钉:中间件开销
<1ms 基准/标签基数有界(上限+溢出桶=等效白名单)/诚实口径(进程生命周期·重启清零)。
llm 打包加 latency_agg 臂=UNION 形改动 → 哨兵覆盖+pre-merge smoke 照 DoD。无真库无网。"""
from __future__ import annotations

import threading
import time

import pytest

import src.infrastructure.metrics as metrics

pytestmark = pytest.mark.unit


# ─────────────── ① 直方图分位数正确性 ───────────────
def test_histogram_quantiles_bucket_interpolation():
    hist = metrics._Histogram()
    for v in (3, 3, 3, 3, 7, 7, 15, 90, 450, 9000):  # 10 个观测·跨 6 桶
        hist.observe(v)
    out = hist.to_dict()
    assert out["count"] == 10 and out["sum_ms"] == pytest.approx(9581.0)
    # p50:target=5·前两桶(≤2:0)+(2,5]:4 → 落 (5,10] 桶内插值(4+2>=5)
    assert 5.0 <= out["p50_ms"] <= 10.0
    assert 2000 <= out["p95_ms"] <= 10000  # 第 9/10 个观测在 (500,1000] 后 → 尾部桶
    assert out["p99_ms"] <= metrics._DEFAULT_BUCKETS_MS[-1]  # +Inf 桶按最后有界上界封顶(诚实低估)


def test_histogram_empty_and_single():
    hist = metrics._Histogram()
    assert hist.quantile(0.5) is None and hist.to_dict()["p95_ms"] is None
    hist.observe(42)
    assert 20 <= hist.quantile(0.5) <= 50  # 单观测=所在桶 (20,50] 内


def test_histogram_merge_across_processes_exact():
    a, b = metrics._Histogram(), metrics._Histogram()
    for v in (3, 7, 90):
        a.observe(v)
    for v in (450, 450, 9000):
        b.observe(v)
    merged = metrics.merge_histogram_series(
        [
            {"histograms": {"h": [{"labels": ["x"], **a.to_dict()}]}},
            {"histograms": {"h": [{"labels": ["x"], **b.to_dict()}]}},
        ],
        "h",
    )
    combined = metrics._Histogram()
    for v in (3, 7, 90, 450, 450, 9000):
        combined.observe(v)
    row = merged[0]
    assert row["count"] == 6
    assert row["p95_ms"] == combined.quantile(0.95)  # ★桶级相加=与单进程同观测精确一致
    assert "buckets" not in row  # 曝光层不带桶明细


# ─────────────── ② contextvar 隔离(并发请求不串) ───────────────
def test_observation_context_isolated_across_threads():
    results: dict[str, dict] = {}

    def worker(name: str, queries: int):
        token = metrics.begin_observation("http", name)
        for _ in range(queries):
            metrics.record_db_query(10.0)
            time.sleep(0.001)
        results[name] = metrics.end_observation(token)

    threads = [threading.Thread(target=worker, args=(f"req{i}", i + 1)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for i in range(4):
        ctx = results[f"req{i}"]
        assert ctx["db_queries"] == i + 1  # ★各线程(contextvars 隔离)互不污染
        assert ctx["db_time_ms"] == pytest.approx((i + 1) * 10.0)


def test_record_outside_observation_is_noop_for_context():
    metrics.record_db_query(5.0)  # 无 begin(如启动期查询)→ 不炸·不串到任何请求
    token = metrics.begin_observation("http", "r")
    ctx = metrics.end_observation(token)
    assert ctx["db_queries"] == 0


# ─────────────── ③ 标签基数上界(溢出桶=等效白名单) ───────────────
def test_label_cardinality_bounded_with_overflow():
    reg = metrics.MetricsRegistry(role="test")
    for i in range(metrics._MAX_LABEL_VALUES + 20):
        reg.counter_inc("c", (f"label{i}",))
    snap = reg.snapshot()
    series = snap["counters"]["c"]
    assert len(series) == metrics._MAX_LABEL_VALUES + 1  # 上限内 + 1 个溢出桶
    overflow = next(e for e in series if e["labels"] == [metrics._OVERFLOW_LABEL])
    assert overflow["value"] == 20  # 超界全归溢出(计数不丢·基数有界)


# ─────────────── ④ 开销基准:observe <1ms ───────────────
def test_observe_overhead_under_1ms():
    reg = metrics.MetricsRegistry(role="bench")
    n = 1000
    started = time.perf_counter()
    for i in range(n):
        reg.histogram_observe("http_request_duration_ms", ("/api/x", "GET"), 12.3)
        reg.counter_inc("http_responses", ("/api/x", "2xx"))
    per_call_ms = (time.perf_counter() - started) * 1000 / n
    assert per_call_ms < 1.0, f"观测开销 {per_call_ms:.3f}ms/次 超 1ms 纪律"


# ─────────────── ⑤ 快照/flush shape ───────────────
def test_snapshot_shape_and_scope_note():
    reg = metrics.MetricsRegistry(role="api")
    reg.histogram_observe("h", ("a",), 5)
    snap = reg.snapshot()
    assert snap["role"] == "api" and "重启清零" in snap["scope_note"]  # 诚实口径恒带
    entry = snap["histograms"]["h"][0]
    assert entry["labels"] == ["a"] and entry["count"] == 1 and len(entry["buckets"]) == len(metrics._DEFAULT_BUCKETS_MS) + 1


def test_flush_writes_role_pid_key(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(
        "src.infrastructure.cache.set_json",
        lambda key, value, *, ttl_seconds: captured.update(key=key, ttl=ttl_seconds, value=value) or True,
    )
    assert metrics.flush_snapshot_to_redis() is True
    assert captured["key"].startswith(f"{metrics.METRICS_KEY_PREFIX}:")
    assert captured["ttl"] == metrics._flush_interval_seconds() * 3  # 进程死=快照自清
