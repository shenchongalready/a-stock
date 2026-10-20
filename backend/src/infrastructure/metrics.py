"""B-P1-8(2026-07-16):轻量进程内指标注册表——统一 HTTP/SQL/上游分段指标。

★边界(派工钉死):不引 Prometheus/OpenTelemetry/新重依赖——纯 stdlib:
计数器 + 固定桶直方图(手写 p50/p95/p99=桶内线性插值)+ contextvar 请求累加器
(DB 查询数/DB 总耗时/cache hit·miss 随请求带)+ daemon 线程周期 flush Redis 快照
(per role:pid·TTL 自清=进程死快照消失)。

★诚实口径:进程生命周期内统计·重启清零·非持久时序(曝光层必须带此标注)。
★基数纪律:每个指标的标签值集合有界(_MAX_LABEL_VALUES·超出归 __overflow__)——
route template/6 队列/provider host 天然小集合,上限是保险丝(等效白名单·免维护硬清单)。
★开销纪律:observe=锁内 bisect+2 次自增(微秒级·基准测钉 <1ms)。
"""
from __future__ import annotations

import bisect
import logging
import os
import threading
import time
from contextvars import ContextVar
from typing import Any

logger = logging.getLogger(__name__)

# 桶上界(ms)·最后一桶=+Inf(隐含)
_DEFAULT_BUCKETS_MS: tuple[float, ...] = (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 30000)
_MAX_LABEL_VALUES = 64
_OVERFLOW_LABEL = "__overflow__"

METRICS_KEY_PREFIX = "a_stock:metrics:v1"


def _flush_interval_seconds() -> int:
    try:
        return max(5, int(os.getenv("OBS_METRICS_FLUSH_SECONDS", "30")))
    except ValueError:
        return 30


def slow_sql_threshold_ms() -> float:
    try:
        return float(os.getenv("OBS_SLOW_SQL_MS", "500"))
    except ValueError:
        return 500.0


class _Histogram:
    __slots__ = ("counts", "total_count", "total_sum")

    def __init__(self) -> None:
        self.counts = [0] * (len(_DEFAULT_BUCKETS_MS) + 1)
        self.total_count = 0
        self.total_sum = 0.0

    def observe(self, value_ms: float) -> None:
        self.counts[bisect.bisect_left(_DEFAULT_BUCKETS_MS, value_ms)] += 1
        self.total_count += 1
        self.total_sum += value_ms

    def quantile(self, q: float) -> float | None:
        """桶内线性插值(上界桶=下界桶上界·+Inf 桶按最后有界桶上界封顶=诚实低估不虚高)。"""
        if self.total_count <= 0:
            return None
        target = q * self.total_count
        cumulative = 0
        for idx, count in enumerate(self.counts):
            if count <= 0:
                continue
            lower = _DEFAULT_BUCKETS_MS[idx - 1] if idx > 0 else 0.0
            upper = _DEFAULT_BUCKETS_MS[idx] if idx < len(_DEFAULT_BUCKETS_MS) else _DEFAULT_BUCKETS_MS[-1]
            if cumulative + count >= target:
                fraction = (target - cumulative) / count
                return round(lower + (upper - lower) * min(1.0, max(0.0, fraction)), 3)
            cumulative += count
        return float(_DEFAULT_BUCKETS_MS[-1])

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.total_count,
            "sum_ms": round(self.total_sum, 3),
            "avg_ms": round(self.total_sum / self.total_count, 3) if self.total_count else None,
            "p50_ms": self.quantile(0.50),
            "p95_ms": self.quantile(0.95),
            "p99_ms": self.quantile(0.99),
            # 桶计数随快照带出:桶边界全进程固定 → 跨进程逐桶相加=精确合并(分位数在合并后重算)
            "buckets": list(self.counts),
        }

    @classmethod
    def from_bucket_counts(cls, counts: list[int], total_sum: float = 0.0) -> "_Histogram":
        hist = cls()
        n = len(hist.counts)
        for idx, value in enumerate(counts[:n]):
            hist.counts[idx] = int(value)
        hist.total_count = sum(hist.counts)
        hist.total_sum = float(total_sum)
        return hist


class MetricsRegistry:
    """进程级单例(role=api/worker/scheduler)。全部操作单锁保护(观测频率 << 锁开销可见阈)。"""

    def __init__(self, role: str = "unknown") -> None:
        self.role = str(role)
        self.started_at = time.time()
        self._lock = threading.Lock()
        self._counters: dict[str, dict[tuple[str, ...], int]] = {}
        self._histograms: dict[str, dict[tuple[str, ...], _Histogram]] = {}
        self._gauges: dict[str, dict[tuple[str, ...], float]] = {}

    def _bounded(self, name: str, family: dict[str, dict], labels: tuple[str, ...]) -> tuple[str, ...]:
        series = family.setdefault(name, {})
        if labels in series or len(series) < _MAX_LABEL_VALUES:
            return labels
        return (_OVERFLOW_LABEL,)  # 基数保险丝:超上界归溢出桶(有界=白名单等效)

    def counter_inc(self, name: str, labels: tuple[str, ...] = (), by: int = 1) -> None:
        with self._lock:
            labels = self._bounded(name, self._counters, labels)
            series = self._counters[name]
            series[labels] = series.get(labels, 0) + int(by)

    def histogram_observe(self, name: str, labels: tuple[str, ...], value_ms: float) -> None:
        with self._lock:
            labels = self._bounded(name, self._histograms, labels)
            series = self._histograms[name]
            hist = series.get(labels)
            if hist is None:
                hist = series[labels] = _Histogram()
            hist.observe(float(value_ms))

    def gauge_set(self, name: str, labels: tuple[str, ...], value: float) -> None:
        with self._lock:
            labels = self._bounded(name, self._gauges, labels)
            self._gauges[name][labels] = float(value)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            counters = {
                name: [{"labels": list(labels), "value": value} for labels, value in series.items()]
                for name, series in self._counters.items()
            }
            histograms = {
                name: [{"labels": list(labels), **hist.to_dict()} for labels, hist in series.items()]
                for name, series in self._histograms.items()
            }
            gauges = {
                name: [{"labels": list(labels), "value": value} for labels, value in series.items()]
                for name, series in self._gauges.items()
            }
        return {
            "role": self.role,
            "pid": os.getpid(),
            "started_at": self.started_at,
            "flushed_at": time.time(),
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "scope_note": "进程生命周期内统计·重启清零·非持久时序",
            "counters": counters,
            "histograms": histograms,
            "gauges": gauges,
        }


_REGISTRY = MetricsRegistry()
_FLUSHER_STARTED = False
_FLUSHER_LOCK = threading.Lock()


def get_registry() -> MetricsRegistry:
    return _REGISTRY


def init_metrics(role: str) -> None:
    """进程入口调用(api=main.py 启动/worker=workers.tasks import 侧):定 role+起 flush 线程。
    幂等;测试环境不调用=零后台线程零 Redis。"""
    global _FLUSHER_STARTED
    _REGISTRY.role = str(role)
    with _FLUSHER_LOCK:
        if _FLUSHER_STARTED:
            return
        _FLUSHER_STARTED = True
    threading.Thread(target=_flush_loop, name="obs-metrics-flush", daemon=True).start()


def _flush_loop() -> None:
    while True:
        time.sleep(_flush_interval_seconds())
        try:
            flush_snapshot_to_redis()
        except Exception:  # noqa: BLE001 - 观测层绝不打挂业务进程
            logger.warning("metrics flush failed", exc_info=True)


def flush_snapshot_to_redis() -> bool:
    from src.infrastructure.cache import set_json

    snap = _REGISTRY.snapshot()
    key = f"{METRICS_KEY_PREFIX}:{snap['role']}:{snap['pid']}"
    # TTL=3×flush 周期:进程死 → 快照自清(读侧不见幽灵进程)
    return set_json(key, snap, ttl_seconds=_flush_interval_seconds() * 3)


def read_all_snapshots() -> list[dict[str, Any]]:
    """ops 读口:scan 全部进程快照(Redis·非 SQL·不进 dashboard SQL 预算)。
    Redis 不可用/无快照 → [](曝光层诚实空态)。"""
    from src.infrastructure.cache import _redis_client  # 同 infrastructure 内部·复用 circuit breaker

    client = _redis_client()
    if client is None:
        return []
    snapshots: list[dict[str, Any]] = []
    try:
        import json as _json

        for key in client.scan_iter(match=f"{METRICS_KEY_PREFIX}:*", count=100):
            raw = client.get(key)
            if raw:
                try:
                    snapshots.append(_json.loads(raw))
                except ValueError:
                    continue
    except Exception:  # noqa: BLE001
        logger.warning("metrics snapshot scan failed", exc_info=True)
        return []
    return sorted(snapshots, key=lambda s: (str(s.get("role")), int(s.get("pid") or 0)))


# ---------------------------------------------------------------------------
# contextvar 请求/任务累加器(①a:HTTP 中间件 begin → postgres/cache 中央钩累加 → 结束读走)
# ---------------------------------------------------------------------------

_OBS_CONTEXT: ContextVar[dict[str, Any] | None] = ContextVar("obs_request_context", default=None)


def begin_observation(kind: str, ident: str) -> Any:
    """kind=http/task·ident=route 或 task:{id}:{type}。返回 token 供 reset(并发请求不串)。"""
    return _OBS_CONTEXT.set({
        "kind": str(kind),
        "ident": str(ident),
        "db_queries": 0,
        "db_time_ms": 0.0,
        "cache_hits": 0,
        "cache_misses": 0,
    })


def end_observation(token: Any) -> dict[str, Any] | None:
    ctx = _OBS_CONTEXT.get()
    _OBS_CONTEXT.reset(token)
    return ctx


def current_observation_ident() -> str | None:
    ctx = _OBS_CONTEXT.get()
    return str(ctx["ident"]) if ctx else None


def record_db_query(elapsed_ms: float) -> None:
    ctx = _OBS_CONTEXT.get()
    if ctx is not None:
        ctx["db_queries"] += 1
        ctx["db_time_ms"] += float(elapsed_ms)


def record_cache_lookup(hit: bool) -> None:
    ctx = _OBS_CONTEXT.get()
    if ctx is not None:
        ctx["cache_hits" if hit else "cache_misses"] += 1
    _REGISTRY.counter_inc("cache_lookups", ("hit" if hit else "miss",))


def record_scheduler_gate_decision(expected_task: str, decision: str, reason: str) -> None:
    """Bounded scheduler decision metric; persistent audit lives in task_runs."""

    _REGISTRY.counter_inc(
        "scheduler_gate_decisions",
        (str(expected_task), str(decision), str(reason)[:80]),
    )


def record_derived_data_freshness(
    dataset: str,
    *,
    latest_ordinal: int | None,
    row_count: int | None,
) -> None:
    """Publish cardinality/freshness gauges without manufacturing missing facts."""

    status = "known" if latest_ordinal is not None and row_count is not None else "unknown"
    labels = (str(dataset), status)
    _REGISTRY.gauge_set("derived_data_latest_date_ordinal", labels, float(latest_ordinal or 0))
    _REGISTRY.gauge_set("derived_data_row_count", labels, float(row_count or 0))


# ---------------------------------------------------------------------------
# 读侧合并(②曝光·ops metrics 段):多进程快照 → 桶级相加精确合并
# ---------------------------------------------------------------------------

def merge_histogram_series(snapshots: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """跨进程合并同名直方图:同 labels 桶逐位相加 → 合并后重算 p50/p95/p99(桶边界固定=精确)。"""
    merged: dict[tuple[str, ...], _Histogram] = {}
    for snap in snapshots:
        for entry in (snap.get("histograms") or {}).get(name, []):
            labels = tuple(str(v) for v in entry.get("labels") or [])
            incoming = _Histogram.from_bucket_counts(list(entry.get("buckets") or []), float(entry.get("sum_ms") or 0.0))
            existing = merged.get(labels)
            if existing is None:
                merged[labels] = incoming
            else:
                for idx in range(len(existing.counts)):
                    existing.counts[idx] += incoming.counts[idx]
                existing.total_count += incoming.total_count
                existing.total_sum += incoming.total_sum
    out = []
    for labels, hist in merged.items():
        row = {"labels": list(labels), **hist.to_dict()}
        row.pop("buckets", None)  # 曝光层不带桶明细(shape 紧凑)
        out.append(row)
    return sorted(out, key=lambda r: -int(r.get("count") or 0))


def merge_counter_series(snapshots: list[dict[str, Any]], name: str) -> dict[tuple[str, ...], int]:
    merged: dict[tuple[str, ...], int] = {}
    for snap in snapshots:
        for entry in (snap.get("counters") or {}).get(name, []):
            labels = tuple(str(v) for v in entry.get("labels") or [])
            merged[labels] = merged.get(labels, 0) + int(entry.get("value") or 0)
    return merged
