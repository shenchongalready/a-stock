"""B-P0-4(2026-07-16):dashboard 冷重算 → 健康 ≤16/fallback ≤17 条集合查询 + 有界并发 4。
手法:同表多段 UNION ALL 打包(段内 ORDER/LIMIT 进子查询+ord 保序)/同表多状态计数
FILTER 合并/派生聚合挪 Python(status_counts=Σ type_counts)/跨 section 共享不变量
(exists 批·日历包·MAX 批·registry)/gate 批量入口(单数据集入口零动)。
★等价门(⑤):shape 零变(投影键序=旧 SELECT 序)·值对拍相等·SWR/TTL 缓存层一字不动;
gate batch vs 逐个 assess 强对拍;closed 复刻 vs data_freshness 对拍防漂移。无真库无网。"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.encoders import jsonable_encoder

import src.services.data_sync.data_quality_gate_service as gate
import src.services.ops.ops_monitoring_service as ops

pytestmark = pytest.mark.unit

_D = date(2026, 7, 15)

_COVERAGE_PAIRS = [
    ("ts_daily_quotes", "trade_date"),
    ("ts_daily_basic", "trade_date"),
    ("ts_adj_factors", "trade_date"),
]
_OTHER_LATEST_PAIRS = [
    ("ts_stock_fund_flows", "trade_date"),
    ("ts_factor_snapshots", "factor_date"),
    ("financial_indicators", "end_date"),
    ("income_statements", "end_date"),
    ("balance_sheets", "end_date"),
    ("cashflow_statements", "end_date"),
    ("ts_dragon_tiger_details", "trade_date"),
]
_ALL_LATEST_PAIRS = [*_COVERAGE_PAIRS, *_OTHER_LATEST_PAIRS]


# ─────────────── ①② FILTER 合并/派生聚合正确性 ───────────────
def test_status_counts_derived_from_type_counts():
    bundle = {
        "type_counts": [
            {"task_type": "a", "status": "done", "cnt": 3, "ord": 1},
            {"task_type": "b", "status": "done", "cnt": 2, "ord": 2},
            {"task_type": "b", "status": "failed", "cnt": 1, "ord": 3},
        ],
    }
    out = ops._task_summary_from_bundle(bundle)
    # 等价:旧 GROUP BY status ORDER BY status ≡ Σ_type(同窗口)·序按 status
    assert out["status_counts"] == [{"status": "done", "count": 5}, {"status": "failed", "count": 1}]
    assert out["type_counts"][0] == {"task_type": "a", "status": "done", "count": 3}


def test_queue_stale_filter_and_recent_by_type_derivation():
    bundle = {
        "queue_status": [
            {"queue_name": "q1", "status": "queued", "cnt": 4, "stale_cnt": 2, "oldest_scheduled_at": "t1", "latest_updated_at": "t2", "ord": 1},
            {"queue_name": "q1", "status": "running", "cnt": 3, "stale_cnt": 0, "oldest_scheduled_at": "t3", "latest_updated_at": "t4", "ord": 2},
            {"queue_name": "q2", "status": "queued", "cnt": 1, "stale_cnt": 1, "oldest_scheduled_at": None, "latest_updated_at": None, "ord": 3},
        ],
        "type_counts": [
            {"task_type": "a", "status": "done", "cnt": 1, "ord": 1},
            {"task_type": "b", "status": "done", "cnt": 9, "ord": 2},
        ],
    }
    out = ops._task_queue_from_bundle(bundle)
    assert out["queued_total"] == 5 and out["running_total"] == 3
    assert out["stale_queued_total"] == 3  # ★仅 queued 组的 FILTER 计数求和(旧独立 COUNT 同谓词)
    assert out["recent_by_type"][0] == {"task_type": "b", "status": "done", "count": 9}  # count DESC 派生
    # shape:queue_status 行五键(stale_cnt 内部列被裁掉)
    assert set(out["queue_status"][0]) == {"queue_name", "status", "count", "oldest_scheduled_at", "latest_updated_at"}


# ─────────────── ③ 有界并发 ≤4 ───────────────
def test_dashboard_uses_bounded_concurrency(monkeypatch):
    captured: dict = {}

    class FakePool:
        def __init__(self, *, max_workers, thread_name_prefix=""):
            captured["max_workers"] = max_workers

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def submit(self, fn, *args, **kwargs):
            class _F:
                def result(_self):
                    raise RuntimeError("stub")

            return _F()

    monkeypatch.setattr(ops, "ThreadPoolExecutor", FakePool)
    monkeypatch.setattr(ops.config_service, "get_system_tushare_runtime_config", lambda: {})
    try:
        ops._build_ops_dashboard_uncached(hours=24)
    except Exception:
        pass  # stub future 必炸·只验并发参数
    assert captured["max_workers"] == 4  # ★禁无界(P2 连接预算紧)
    assert ops._DASHBOARD_QUERY_CONCURRENCY == 4


# ─────────────── ④ SQL 计数门:冷重算健康 ≤16 / fallback ≤17 条 ───────────────
def _dispatch_fake(
    counter: list[str],
    *,
    bounded_empty_tables: set[str] | None = None,
    market_summary_complete: bool = True,
    market_primary_error: bool = False,
    market_monthly_complete: bool = True,
    market_monthly_error: bool = False,
):
    """按 SQL 特征返回最小可组装行集(空日历会触发旧函数兜底多查——喂真值防虚高)。"""
    empty_tables = bounded_empty_tables or set()

    def fake(sql, params=None):
        counter.append(sql)
        if "trade_calendar" in sql and "expected" in sql.lower():
            return [{
                "today_open": _D, "prev_open": date(2026, 7, 14),
                "expected_today": [date(2026, 7, 11), date(2026, 7, 14), _D],
                "expected_prev": [date(2026, 7, 10), date(2026, 7, 11), date(2026, 7, 14)],
            }]
        if "data_source_health" in sql and "unnest" in sql:
            # ⑥收尾 meta 批形(exists 段+source_health 空段)
            return [
                {"section": "exists", "ord": 0, "table_name": str(t), "present": True}
                for t in (params or {}).get("tables", [])
            ]
        if "data_coverage_summary_state" in sql:
            if "requested_bounds(table_name, ord)" in sql:
                is_monthly = "LEFT JOIN data_coverage_monthly_summary summary" in sql
                if is_monthly and market_monthly_error:
                    raise RuntimeError("monthly summary unavailable")
                if not is_monthly and market_primary_error:
                    raise RuntimeError("final summary unavailable")
                if (is_monthly and not market_monthly_complete) or (
                    not is_monthly and not market_summary_complete
                ):
                    return []
                return [
                    {
                        "section": "bounds",
                        "ord": None,
                        "table_name": str(table),
                        "earliest_d": date(2020, 1, 1),
                        "latest_d": _D,
                        "earliest_ts": None,
                        "latest_ts": None,
                    }
                    for table in (params or {}).get("summary_tables", [])
                ]
            return [
                {"table_name": str(table), "latest": _D}
                for table in (params or {}).get("tables", [])
            ]
        if "to_regclass" in sql and "unnest" in sql:
            return [{"table_name": str(t), "present": True} for t in (params or {}).get("tables", [])]
        if any(f"SELECT '{table}' AS table_name" in sql for table, _ in _ALL_LATEST_PAIRS) and (
            ") AS latest" in sql or " AS latest FROM" in sql
        ):
            rows = []
            for segment in sql.split("UNION ALL"):
                table = segment.split("'")[1]
                rows.append({
                    "table_name": table,
                    "latest": None if table in empty_tables and ":recent_start" in segment else _D,
                })
            return rows
        return []

    return fake


def test_cold_rebuild_sql_count_within_budget(monkeypatch):
    counter: list[str] = []
    fake = _dispatch_fake(counter)
    # 覆盖全部 fetch 入口(ops 打包/gate 批/registry/llm/config)
    monkeypatch.setattr(ops, "fetch_all", fake)
    monkeypatch.setattr(gate, "fetch_all", fake)
    import src.infrastructure.llm_usage_meter as meter
    import src.services.data_sync.data_freshness as freshness

    monkeypatch.setattr(meter, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_val", lambda sql, params=None: counter.append(sql) or None)
    monkeypatch.setattr(ops.config_service, "get_system_tushare_runtime_config", lambda: counter.append("cfg:system_provider_settings") or {})
    monkeypatch.setattr(ops, "get_tushare_runtime_telemetry", lambda: {})
    monkeypatch.setattr(ops, "cache_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "startup_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "worker_heartbeat_snapshot", lambda: {"active_count": 0, "workers": [], "redis_available": False})
    monkeypatch.setattr(ops, "list_jobs", lambda: [])
    # ⑥收尾(a)盲区修:_system_health_summary 不再 mock——真径走 classify(source_health/
    # rawcap 两注入=零查);上轮 mock 掉它=其内部真实查询不进预算=假绿(真库 17>15)。
    # 会发 SQL 的路径一律真跑;只 mock 非 SQL 依赖(Redis 心跳/telemetry/APScheduler)。
    monkeypatch.setattr(ops.rawcap_cfg, "LLM_RAW_CAPTURE_ENABLED", True)  # 钉 enabled=rawcap 并入径

    out = ops._build_ops_dashboard_uncached(hours=24)
    assert len(counter) <= 16, f"冷重算 SQL 数超预算: {len(counter)}\n" + "\n---\n".join(str(s)[:120] for s in counter)
    # 正常路径无 error 键(全部 section 组装成功)
    assert all("error" not in (out.get(k) or {}) for k in ("tasks", "worker", "sync", "sync_units", "market", "data_lag", "data_quality_gate", "events", "scheduler"))
    assert out["system_health"]["signals"]["source_health"]["status"]  # classify 真跑(非 mock 桩)
    assert out["system_health"]["signals"]["llm_raw_capture"]["state"] == "ENABLED"  # rawcap 注入径真跑


def test_cold_rebuild_bounded_fallback_sql_count_within_budget(monkeypatch):
    counter: list[str] = []
    fake = _dispatch_fake(counter, bounded_empty_tables={"ts_factor_snapshots"})
    monkeypatch.setattr(ops, "fetch_all", fake)
    monkeypatch.setattr(gate, "fetch_all", fake)
    import src.infrastructure.llm_usage_meter as meter
    import src.services.data_sync.data_freshness as freshness

    monkeypatch.setattr(meter, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_val", lambda sql, params=None: counter.append(sql) or None)
    monkeypatch.setattr(
        ops.config_service,
        "get_system_tushare_runtime_config",
        lambda: counter.append("cfg:system_provider_settings") or {},
    )
    monkeypatch.setattr(ops, "get_tushare_runtime_telemetry", lambda: {})
    monkeypatch.setattr(ops, "cache_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "startup_runtime_status", lambda: {})
    monkeypatch.setattr(
        ops,
        "worker_heartbeat_snapshot",
        lambda: {"active_count": 0, "workers": [], "redis_available": False},
    )
    monkeypatch.setattr(ops, "list_jobs", lambda: [])
    monkeypatch.setattr(ops.rawcap_cfg, "LLM_RAW_CAPTURE_ENABLED", True)

    out = ops._build_ops_dashboard_uncached(hours=24)

    assert len(counter) <= 17, f"fallback 冷重算 SQL 数超预算: {len(counter)}"
    fallback_queries = [
        sql
        for sql in counter
        if "SELECT 'ts_factor_snapshots' AS table_name" in sql
        and ":recent_start" not in sql
        and ") AS latest" in sql
    ]
    assert len(fallback_queries) == 1
    assert all(
        "error" not in (out.get(section) or {})
        for section in (
            "tasks", "worker", "sync", "sync_units", "market", "data_lag",
            "data_quality_gate", "events", "scheduler",
        )
    )


def test_cold_rebuild_market_bounds_fallback_sql_count_within_budget(monkeypatch):
    counter: list[str] = []
    fake = _dispatch_fake(counter, market_summary_complete=False)
    monkeypatch.setattr(ops, "fetch_all", fake)
    monkeypatch.setattr(gate, "fetch_all", fake)
    import src.infrastructure.llm_usage_meter as meter
    import src.services.data_sync.data_freshness as freshness

    monkeypatch.setattr(meter, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_val", lambda sql, params=None: counter.append(sql) or None)
    monkeypatch.setattr(
        ops.config_service,
        "get_system_tushare_runtime_config",
        lambda: counter.append("cfg:system_provider_settings") or {},
    )
    monkeypatch.setattr(ops, "get_tushare_runtime_telemetry", lambda: {})
    monkeypatch.setattr(ops, "cache_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "startup_runtime_status", lambda: {})
    monkeypatch.setattr(
        ops,
        "worker_heartbeat_snapshot",
        lambda: {"active_count": 0, "workers": [], "redis_available": False},
    )
    monkeypatch.setattr(ops, "list_jobs", lambda: [])
    monkeypatch.setattr(ops.rawcap_cfg, "LLM_RAW_CAPTURE_ENABLED", True)

    ops._build_ops_dashboard_uncached(hours=24)

    assert len(counter) <= 17, f"market fallback 冷重算 SQL 数超预算: {len(counter)}"
    fallback_queries = [
        sql
        for sql in counter
        if "FROM ts_daily_quotes" in sql
        and "FROM ts_daily_basic" in sql
        and " AS earliest_d" in sql
        and "NULL::timestamptz AS earliest_ts" in sql
        and "FROM data_sync_progress" not in sql
    ]
    assert len(fallback_queries) == 1


def _wire_cold_dashboard_budget(monkeypatch, counter, fake):
    monkeypatch.setattr(ops, "fetch_all", fake)
    monkeypatch.setattr(gate, "fetch_all", fake)
    import src.infrastructure.llm_usage_meter as meter
    import src.services.data_sync.data_freshness as freshness

    monkeypatch.setattr(meter, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_val", lambda sql, params=None: counter.append(sql) or None)
    monkeypatch.setattr(
        ops.config_service,
        "get_system_tushare_runtime_config",
        lambda: counter.append("cfg:system_provider_settings") or {},
    )
    monkeypatch.setattr(ops, "get_tushare_runtime_telemetry", lambda: {})
    monkeypatch.setattr(ops, "cache_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "startup_runtime_status", lambda: {})
    monkeypatch.setattr(
        ops,
        "worker_heartbeat_snapshot",
        lambda: {"active_count": 0, "workers": [], "redis_available": False},
    )
    monkeypatch.setattr(ops, "list_jobs", lambda: [])
    monkeypatch.setattr(ops.rawcap_cfg, "LLM_RAW_CAPTURE_ENABLED", True)


def test_cold_rebuild_primary_error_monthly_fallback_within_budget(monkeypatch):
    counter: list[str] = []
    fake = _dispatch_fake(counter, market_primary_error=True)
    _wire_cold_dashboard_budget(monkeypatch, counter, fake)

    out = ops._build_ops_dashboard_uncached(hours=24)

    assert len(counter) <= 17, f"monthly fallback 冷重算 SQL 数超预算: {len(counter)}"
    market_queries = [sql for sql in counter if "requested_bounds(table_name, ord)" in sql]
    assert len(market_queries) == 2
    assert "LEFT JOIN data_coverage_summary summary" in market_queries[0]
    assert "LEFT JOIN data_coverage_monthly_summary summary" in market_queries[1]
    assert "error" not in out["market"]


def test_cold_rebuild_dual_summary_failure_within_correctness_budget(monkeypatch):
    counter: list[str] = []
    fake = _dispatch_fake(
        counter,
        market_primary_error=True,
        market_monthly_complete=False,
    )
    _wire_cold_dashboard_budget(monkeypatch, counter, fake)

    out = ops._build_ops_dashboard_uncached(hours=24)

    assert len(counter) <= 18, f"dual fallback 冷重算 SQL 数超预算: {len(counter)}"
    market_queries = [
        sql
        for sql in counter
        if "FROM data_sync_progress" in sql and "timescaledb_information.chunks" in sql
    ]
    assert len(market_queries) == 3
    assert "LEFT JOIN data_coverage_summary summary" in market_queries[0]
    assert "LEFT JOIN data_coverage_monthly_summary summary" in market_queries[1]
    assert "data_coverage_summary" not in market_queries[2]
    assert "FROM ts_daily_quotes" in market_queries[2]
    assert "FROM ts_daily_basic" in market_queries[2]
    assert "error" not in out["market"]


def _latest_rows_for_sql(sql: str, values: dict[str, date | None]) -> list[dict]:
    return [
        {"table_name": table, "latest": value}
        for table, value in values.items()
        if f"'{table}'" in sql
    ]


def _sql_segment(sql: str, table: str) -> str:
    return sql.split(f"'{table}'", 1)[1].split("UNION ALL", 1)[0]


def test_dashboard_latest_all_ready_uses_summary_and_mixed_physical_sql(monkeypatch):
    calls: list[tuple[str, dict]] = []
    values = {table: _D - timedelta(days=idx) for idx, (table, _) in enumerate(_ALL_LATEST_PAIRS)}

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if "data_coverage_summary_state" in sql:
            return [
                {"table_name": table, "latest": values[table]}
                for table, _ in _COVERAGE_PAIRS
            ]
        return _latest_rows_for_sql(sql, values)

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(_ALL_LATEST_PAIRS)

    assert list(out) == [table for table, _ in _ALL_LATEST_PAIRS]
    assert out == values
    assert len(calls) == 2
    summary_sql, summary_params = calls[0]
    assert summary_params["tables"] == [table for table, _ in _COVERAGE_PAIRS]
    assert "JOIN data_coverage_summary_state state" in summary_sql
    assert "state.status = 'READY'" in summary_sql
    assert "LEFT JOIN data_coverage_summary summary" in summary_sql
    assert "WHERE ready_gate.all_ready" in summary_sql

    physical_sql, physical_params = calls[1]
    assert physical_params == {
        "recent_start": date.today() - timedelta(days=ops._DASHBOARD_LATEST_LOOKBACK_DAYS),
    }
    assert all(table not in physical_sql for table, _ in _COVERAGE_PAIRS)
    for table, column in _OTHER_LATEST_PAIRS[:2]:
        segment = _sql_segment(physical_sql, table)
        assert f"WHERE {column} IS NOT NULL" in segment
        assert f"AND {column} >= :recent_start" in segment
        assert f"ORDER BY {column} DESC NULLS LAST LIMIT 1" in segment
        assert f"MAX({column})" not in segment
    for table, column in _OTHER_LATEST_PAIRS[2:-1]:
        assert f"MAX({column}) AS latest FROM {table}" in _sql_segment(physical_sql, table)
        assert ":recent_start" not in _sql_segment(physical_sql, table)
    dragon_table, dragon_column = _OTHER_LATEST_PAIRS[-1]
    dragon_segment = _sql_segment(physical_sql, dragon_table)
    assert f"MAX({dragon_column}) AS latest FROM {dragon_table}" in dragon_segment
    assert f"WHERE {dragon_column} >= :recent_start" in dragon_segment


def test_dashboard_latest_computes_one_cutoff_and_scopes_it_to_three_arms(monkeypatch):
    calls: list[tuple[str, dict]] = []

    class CountingDate(date):
        today_calls = 0

        @classmethod
        def today(cls):
            cls.today_calls += 1
            return cls(2026, 7, 18)

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        return [
            {"table_name": table, "latest": CountingDate(2026, 7, 15)}
            for table, _ in _OTHER_LATEST_PAIRS
            if f"'{table}'" in sql
        ]

    monkeypatch.setattr(ops, "date", CountingDate)
    monkeypatch.setattr(ops, "fetch_all", fake)
    ops._dashboard_latest_dates_batch(_OTHER_LATEST_PAIRS)

    assert CountingDate.today_calls == 1
    assert len(calls) == 1
    physical_sql, physical_params = calls[0]
    assert physical_params == {"recent_start": CountingDate(2025, 7, 18)}
    assert physical_sql.count(":recent_start") == 3
    for table, _ in _OTHER_LATEST_PAIRS:
        segment = _sql_segment(physical_sql, table)
        assert (":recent_start" in segment) is (table in ops._BOUNDED_LATEST_TABLES)


def test_dashboard_latest_all_bounded_empty_uses_one_unbounded_fallback(monkeypatch):
    calls: list[tuple[str, dict]] = []
    old_values = {
        "ts_stock_fund_flows": date(2020, 1, 2),
        "ts_factor_snapshots": date(2020, 1, 3),
        "ts_dragon_tiger_details": date(2020, 1, 4),
    }

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if "data_coverage_summary_state" in sql:
            return [{"table_name": table, "latest": _D} for table, _ in _COVERAGE_PAIRS]
        if ":recent_start" in sql:
            return [
                {
                    "table_name": table,
                    "latest": None if table in ops._BOUNDED_LATEST_TABLES else _D,
                }
                for table, _ in _OTHER_LATEST_PAIRS
            ]
        return _latest_rows_for_sql(sql, old_values)

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(_ALL_LATEST_PAIRS)

    assert len(calls) == 3
    fallback_sql, fallback_params = calls[2]
    assert fallback_params == {}
    assert ":recent_start" not in fallback_sql
    assert set(old_values) == {table for table in old_values if f"'{table}'" in fallback_sql}
    for table, column in _OTHER_LATEST_PAIRS[:2]:
        segment = _sql_segment(fallback_sql, table)
        assert f"WHERE {column} IS NOT NULL" in segment
        assert f"ORDER BY {column} DESC NULLS LAST LIMIT 1" in segment
    dragon_table, dragon_column = _OTHER_LATEST_PAIRS[-1]
    assert f"MAX({dragon_column}) AS latest FROM {dragon_table}" in _sql_segment(
        fallback_sql,
        dragon_table,
    )
    assert {table: out[table] for table in old_values} == old_values


def test_dashboard_latest_only_factor_empty_fallback_contains_only_factor(monkeypatch):
    calls: list[tuple[str, dict]] = []
    factor_old = date(2020, 2, 3)

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if "data_coverage_summary_state" in sql:
            return [{"table_name": table, "latest": _D} for table, _ in _COVERAGE_PAIRS]
        if ":recent_start" in sql:
            return [
                {
                    "table_name": table,
                    "latest": None if table == "ts_factor_snapshots" else _D,
                }
                for table, _ in _OTHER_LATEST_PAIRS
            ]
        return [{"table_name": "ts_factor_snapshots", "latest": factor_old}]

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(_ALL_LATEST_PAIRS)

    assert len(calls) == 3
    fallback_sql, fallback_params = calls[2]
    assert fallback_params == {}
    assert "'ts_factor_snapshots'" in fallback_sql
    assert "'ts_stock_fund_flows'" not in fallback_sql
    assert "'ts_dragon_tiger_details'" not in fallback_sql
    assert ":recent_start" not in fallback_sql
    assert out["ts_factor_snapshots"] == factor_old


@pytest.mark.parametrize(
    ("case", "offsets_by_table"),
    [
        (
            "only_old_rows",
            {
                "ts_stock_fund_flows": [-800, -700],
                "ts_factor_snapshots": [-650],
                "ts_dragon_tiger_details": [-900, -500],
            },
        ),
        (
            "empty_tables",
            {table: [] for table in ops._BOUNDED_LATEST_TABLES},
        ),
        (
            "all_null",
            {table: [None, None] for table in ops._BOUNDED_LATEST_TABLES},
        ),
        (
            "inside_outside_mixed",
            {
                "ts_stock_fund_flows": [-700, -10],
                "ts_factor_snapshots": [None, -500],
                "ts_dragon_tiger_details": [None, -400, -20],
            },
        ),
    ],
)
def test_dashboard_latest_bounded_then_unbounded_is_strictly_equivalent(
    monkeypatch,
    case,
    offsets_by_table,
):
    calls: list[tuple[str, dict]] = []
    today = date.today()
    target_pairs = [
        pair
        for pair in _OTHER_LATEST_PAIRS
        if pair[0] in ops._BOUNDED_LATEST_TABLES
    ]
    rows_by_table = {
        table: [today + timedelta(days=offset) if offset is not None else None for offset in offsets]
        for table, offsets in offsets_by_table.items()
    }
    expected = {
        table: max((value for value in values if value is not None), default=None)
        for table, values in rows_by_table.items()
    }

    def fake(sql, params=None):
        bound = params or {}
        calls.append((sql, bound))
        result = []
        for table, _ in target_pairs:
            if f"'{table}'" not in sql:
                continue
            values = [value for value in rows_by_table[table] if value is not None]
            if ":recent_start" in _sql_segment(sql, table):
                values = [value for value in values if value >= bound["recent_start"]]
            result.append({"table_name": table, "latest": max(values, default=None)})
        return result

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(target_pairs)

    assert out == expected, case
    assert len(calls) == 2, case
    fallback_sql, fallback_params = calls[1]
    assert fallback_params == {}
    cutoff = today - timedelta(days=ops._DASHBOARD_LATEST_LOOKBACK_DAYS)
    expected_fallback = {
        table
        for table, values in rows_by_table.items()
        if max((value for value in values if value is not None and value >= cutoff), default=None) is None
    }
    actual_fallback = {
        table
        for table in ops._BOUNDED_LATEST_TABLES
        if f"'{table}'" in fallback_sql
    }
    assert actual_fallback == expected_fallback, case


def test_dashboard_latest_ready_summary_zero_rows_still_returns_none(monkeypatch):
    calls: list[str] = []

    def fake(sql, params=None):
        calls.append(sql)
        return [
            {"table_name": "ts_daily_quotes", "latest": None},
            {"table_name": "ts_daily_basic", "latest": _D},
            {"table_name": "ts_adj_factors", "latest": _D - timedelta(days=1)},
        ]

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(_COVERAGE_PAIRS)

    assert out == {
        "ts_daily_quotes": None,
        "ts_daily_basic": _D,
        "ts_adj_factors": _D - timedelta(days=1),
    }
    assert len(calls) == 1
    assert "LEFT JOIN data_coverage_summary" in calls[0]


@pytest.mark.parametrize("state", ["PENDING", "FAILED", "missing"])
def test_dashboard_latest_non_ready_state_falls_back_entire_eligible_group(
    monkeypatch,
    state,
):
    calls: list[tuple[str, dict]] = []
    non_ready_table = {
        "PENDING": "ts_daily_quotes",
        "FAILED": "ts_daily_basic",
        "missing": "ts_adj_factors",
    }[state]

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if "data_coverage_summary_state" in sql:
            # The production query emits only READY state rows; simulate one
            # requested table being PENDING, FAILED, or absent from state.
            return [
                {"table_name": table, "latest": date(1999, 1, 1)}
                for table, _ in _COVERAGE_PAIRS
                if table != non_ready_table
            ]
        return [{"table_name": table, "latest": _D} for table, _ in _COVERAGE_PAIRS]

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(_COVERAGE_PAIRS)

    assert out == {table: _D for table, _ in _COVERAGE_PAIRS}
    assert len(calls) == 2
    assert "state.status = 'READY'" in calls[0][0]
    physical_sql, physical_params = calls[1]
    assert physical_params == {}
    assert ":recent_start" not in physical_sql
    for table, column in _COVERAGE_PAIRS:
        assert f"MAX({column}) AS latest FROM {table}" in _sql_segment(physical_sql, table)
        assert "ORDER BY" not in _sql_segment(physical_sql, table)


def test_dashboard_latest_summary_exception_warns_and_falls_back(monkeypatch, caplog):
    calls: list[tuple[str, dict]] = []

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if len(calls) == 1:
            raise RuntimeError("summary unavailable")
        return [{"table_name": table, "latest": _D} for table, _ in _COVERAGE_PAIRS]

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(_COVERAGE_PAIRS)

    assert out == {table: _D for table, _ in _COVERAGE_PAIRS}
    assert len(calls) == 2
    assert calls[1][1] == {}
    assert ":recent_start" not in calls[1][0]
    assert "coverage-summary latest read failed" in caplog.text


def test_dashboard_latest_validates_identifiers_and_handles_empty_pairs(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(ops, "fetch_all", lambda sql, params=None: calls.append(sql) or [])

    assert ops._dashboard_latest_dates_batch([]) == {}
    with pytest.raises(ValueError, match="unsafe SQL table"):
        ops._dashboard_latest_dates_batch([("ts_daily_quotes; DROP TABLE task_runs", "trade_date")])
    with pytest.raises(ValueError, match="unsafe SQL column"):
        ops._dashboard_latest_dates_batch([("ts_daily_quotes", "trade_date; DROP")])
    assert calls == []


def test_dashboard_latest_keeps_input_order_and_missing_physical_rows_as_none(monkeypatch):
    pairs = [
        ("ts_factor_snapshots", "factor_date"),
        ("ts_daily_quotes", "trade_date"),
        ("financial_indicators", "end_date"),
        ("ts_stock_fund_flows", "trade_date"),
    ]

    summary_params: list[dict] = []

    def fake(sql, params=None):
        if "data_coverage_summary_state" in sql:
            summary_params.append(params or {})
            return [{"table_name": "ts_daily_quotes", "latest": None}]
        return [{"table_name": "ts_stock_fund_flows", "latest": _D}]

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._dashboard_latest_dates_batch(pairs)

    assert list(out) == [table for table, _ in pairs]
    assert out == {
        "ts_factor_snapshots": None,
        "ts_daily_quotes": None,
        "financial_indicators": None,
        "ts_stock_fund_flows": _D,
    }
    assert summary_params == [{"tables": ["ts_daily_quotes"]}]


def test_dashboard_latest_candidate_keeps_business_json_equal(monkeypatch):
    counter: list[str] = []
    fake = _dispatch_fake(counter)
    monkeypatch.setattr(ops, "fetch_all", fake)
    monkeypatch.setattr(gate, "fetch_all", fake)
    import src.infrastructure.llm_usage_meter as meter
    import src.services.data_sync.data_freshness as freshness

    monkeypatch.setattr(meter, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_all", fake)
    monkeypatch.setattr(freshness, "fetch_val", lambda sql, params=None: counter.append(sql) or None)
    monkeypatch.setattr(ops.config_service, "get_system_tushare_runtime_config", lambda: {})
    monkeypatch.setattr(ops, "get_tushare_runtime_telemetry", lambda: {})
    monkeypatch.setattr(ops, "cache_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "startup_runtime_status", lambda: {})
    monkeypatch.setattr(
        ops,
        "worker_heartbeat_snapshot",
        lambda: {"active_count": 0, "workers": [], "redis_available": False},
    )
    monkeypatch.setattr(ops, "list_jobs", lambda: [])
    monkeypatch.setattr(ops.rawcap_cfg, "LLM_RAW_CAPTURE_ENABLED", True)

    candidate = ops._dashboard_latest_dates_batch
    monkeypatch.setattr(
        ops,
        "_dashboard_latest_dates_batch",
        lambda pairs: {table: _D for table, _ in pairs},
    )
    baseline = jsonable_encoder(ops._build_ops_dashboard_uncached(hours=24))
    monkeypatch.setattr(ops, "_dashboard_latest_dates_batch", candidate)
    optimized = jsonable_encoder(ops._build_ops_dashboard_uncached(hours=24))
    baseline.pop("generated_at", None)
    optimized.pop("generated_at", None)
    baseline["system_health"].pop("generated_at", None)
    optimized["system_health"].pop("generated_at", None)

    assert optimized == baseline


# ─────────────── ⑤ shape 快照对拍(投影键序=旧 SELECT 序) ───────────────
def test_section_shapes_match_old_projection():
    task_bundle = {
        "active": [{k: None for k in (*ops._TASK_ACTIVE_KEYS, "cnt", "stale_cnt", "ord", "section")}],
        "recent_errors": [{k: None for k in (*ops._TASK_RECENT_ERROR_KEYS, "ord")}],
        "recent": [{k: None for k in (*ops._TASK_RECENT_KEYS, "ord")}],
        "type_counts": [{"task_type": "a", "status": "s", "cnt": 1, "ord": 1}],
        "queue_status": [],
    }
    tasks = ops._task_summary_from_bundle(task_bundle)
    assert list(tasks["active"][0]) == list(ops._TASK_ACTIVE_KEYS)  # 键序=旧 SELECT 序·超集列裁净
    assert list(tasks["recent_errors"][0]) == list(ops._TASK_RECENT_ERROR_KEYS)
    assert list(tasks["recent"][0]) == list(ops._TASK_RECENT_KEYS)
    assert list(tasks["type_counts"][0]) == ["task_type", "status", "count"]

    sync = ops._sync_summary_from_bundles(
        {"active": [{k: None for k in (*ops._SYNC_JOB_KEYS, "ord")}], "recent": []},
        {"counts": [{"dataset": "d", "status": "OK", "cnt": 1, "sum_rows": 2, "ord": 1}], "errors": [], "recent": [{k: None for k in (*ops._SYNC_PROGRESS_KEYS, "ord")}]},
    )
    assert list(sync["active_jobs"][0]) == list(ops._SYNC_JOB_KEYS)
    assert list(sync["progress_counts"][0]) == ["dataset", "status", "count", "rows_synced"]
    assert list(sync["recent_progress"][0]) == list(ops._SYNC_PROGRESS_KEYS)

    events = ops._event_validation_summary_from_bundle({
        "status_counts": [{"status": "empty", "cnt": 1, "ord": 1}],
        "by_event_date": [{"event_date": _D, "status": "empty", "cnt": 1, "ord": 1}],
        "returns_by_horizon": [{"horizon_days": 1, "cnt": 2, "with_return": 1, "avg_return_pct": None, "ord": 1}],
    })
    assert list(events["status_counts"][0]) == ["status", "count"]
    assert list(events["by_event_date"][0]) == ["event_date", "status", "count"]
    assert list(events["returns_by_horizon"][0]) == ["horizon_days", "count", "with_return", "avg_return_pct"]

    units = ops._sync_units_summary_from_bundle({
        "status_counts": [{"status": "OK", "cnt": 1, "ord": 1}],
        "group_counts": [{"group_key": "g", "dataset": "d", "provider": "p", "status": "OK", "cnt": 1, "ord": 1}],
        "recent_errors": [{k: None for k in (*ops._UNIT_ERROR_KEYS, "ord")}],
        "recent": [{k: None for k in (*ops._UNIT_RECENT_KEYS, "ord")}],
    })
    assert list(units["group_counts"][0]) == ["group_key", "dataset", "provider", "status", "count"]
    assert list(units["recent_errors"][0]) == list(ops._UNIT_ERROR_KEYS)
    assert list(units["recent"][0]) == list(ops._UNIT_RECENT_KEYS)
    # 缺表 note 形(旧 shape)
    missing = ops._sync_units_summary_from_bundle(None)
    assert missing["note"] == "data_sync_units table missing"


def test_scheduler_shape_and_plan_join():
    bundle = {
        "recent_runs": [{k: None for k in (*ops._SCHED_RUN_KEYS, "ord")}],
        "status_counts": [{"status": "OK", "cnt": 2, "ord": 1}],
        "recent_errors": [{k: None for k in (*ops._SCHED_ERROR_KEYS, "ord")}],
        "latest_by_job": [{"job_name": "j1", "status": "OK", "started_at": None, "finished_at": None, "latency_ms": 5, "result_payload": {"skipped": True, "reason": "r"}, "error_message": None, "ord": 0}],
    }
    out_jobs = [{"name": "j1", "next_run_at": None}]
    import src.services.ops.ops_monitoring_service as mod

    orig = mod.list_jobs
    mod.list_jobs = lambda: out_jobs
    try:
        out = ops._scheduler_summary_from_bundle(bundle)
    finally:
        mod.list_jobs = orig
    assert list(out["recent_runs"][0]) == list(ops._SCHED_RUN_KEYS)
    assert out["status_counts"] == [{"status": "OK", "count": 2}]
    assert out["plan"][0]["last_status"] == "OK" and out["plan"][0]["last_skip_reason"] == "r"  # latest_by_job JOIN 语义不变


# ─────────────── ⑤ gate batch vs 逐个 assess 强对拍 ───────────────
def _wire_gate_data(monkeypatch):
    """两路径(单 assess 的 freshness 函数面 vs batch 的批查询面)喂一致数据。"""
    latest_map = {"ts_daily_quotes": _D, "ts_daily_basic": _D, "ts_adj_factors": date(2026, 7, 14), "ts_stock_fund_flows": _D, "ts_factor_snapshots": None}
    expected = [date(2026, 7, 9), date(2026, 7, 10), date(2026, 7, 11), date(2026, 7, 14), _D]
    present = {t: [d for d in expected if not (t == "ts_adj_factors" and d == _D)] for t in latest_map}
    now = datetime(2026, 7, 16, 7, 30)

    # 单 assess 面(data_freshness 函数)
    monkeypatch.setattr(gate, "table_exists", lambda t: latest_map.get(t) is not None or t != "ts_factor_snapshots")
    monkeypatch.setattr(gate, "latest_table_date", lambda t, c: latest_map.get(t))
    monkeypatch.setattr(gate, "latest_closed_trade_date", lambda cur: _D)
    monkeypatch.setattr(gate, "expected_open_trade_dates", lambda *, end, window_days: expected if end else [])
    monkeypatch.setattr(gate, "_present_dates", lambda *, table_name, date_col, dates: present.get(table_name, []))
    # batch 面(批查询)
    monkeypatch.setattr(gate, "tables_exist_batch", lambda tables: {t: (latest_map.get(t) is not None or t != "ts_factor_snapshots") for t in tables})
    monkeypatch.setattr(gate, "max_dates_batch", lambda pairs: {t: latest_map.get(t) for t, _ in pairs})
    monkeypatch.setattr(
        gate, "_present_dates_batch",
        lambda entries, *, dates: {key: present.get(table, []) for key, table, _ in entries},
    )
    monkeypatch.setattr(gate, "_anomaly_totals_batch", lambda specs, lm: {})
    monkeypatch.setattr(gate, "_assess_physical_anomaly", lambda ds, spec, *, latest: {"count": 0, "by_column": {}, "samples": []})
    monkeypatch.setattr(gate, "_assess_limit_breach_anomaly", lambda spec, *, latest: {"count": 0, "by_column": {}, "samples": []})
    return now


def test_gate_batch_equals_sequential_assess(monkeypatch):
    now = _wire_gate_data(monkeypatch)
    datasets = [ds for _, ds in ops.DATA_QUALITY_GATE_DASHBOARD_DATASETS]
    single = [gate.assess_data_quality(ds, check_anomaly=True, now=now) for ds in datasets]
    batch = gate.assess_data_quality_batch(datasets, check_anomaly=True, now=now)
    assert batch == single  # ★强等价:同序同 shape 同值(含 coverage/reasons/anomaly)


def test_gate_batch_honors_prefetched(monkeypatch):
    now = _wire_gate_data(monkeypatch)
    calls = {"exists": 0, "max": 0}
    monkeypatch.setattr(gate, "tables_exist_batch", lambda tables: calls.__setitem__("exists", calls["exists"] + 1) or {})
    monkeypatch.setattr(gate, "max_dates_batch", lambda pairs: calls.__setitem__("max", calls["max"] + 1) or {})
    datasets = [ds for _, ds in ops.DATA_QUALITY_GATE_DASHBOARD_DATASETS]
    specs = gate.dataset_specs()
    tables = {str(specs[ds]["table"]) for ds in datasets}
    batch = gate.assess_data_quality_batch(
        datasets,
        check_anomaly=True,
        now=now,
        prefetched={
            "exists": {t: True for t in tables},
            "latest": {t: _D for t in tables},
            "trade_target": _D,
            "expected_dates": [_D],
        },
    )
    assert calls == {"exists": 0, "max": 0}  # ★prefetched 全命中=零批查询(dashboard 注入共享)
    assert len(batch) == len(datasets) and all(v["target_trade_date"] == _D.isoformat() for v in batch)


# ─────────────── ⑤ closed 复刻对拍(防与 data_freshness 漂移) ───────────────
def test_closed_target_replica_matches_data_freshness(monkeypatch):
    import src.services.data_sync.data_freshness as freshness

    open_dates = [date(2026, 7, 10), date(2026, 7, 11), date(2026, 7, 14), _D, date(2026, 7, 16)]

    def fake_latest_open(today=None):
        cur = today or date.today()
        cands = [d for d in open_dates if d <= cur]
        return max(cands) if cands else None

    monkeypatch.setattr(freshness, "latest_open_trade_date", fake_latest_open)
    for now in (
        datetime(2026, 7, 16, 7, 30),   # 开市日盘前 → 昨开市日
        datetime(2026, 7, 16, 15, 1),   # 开市日收盘后 → 当日
        datetime(2026, 7, 16, 14, 59),  # 收盘前 → 昨开市日
        datetime(2026, 7, 12, 12, 0),   # 周日 → 上一开市日
    ):
        cal = {"today_open": fake_latest_open(now.date()), "prev_open": fake_latest_open(now.date() - timedelta(days=1))}
        assert ops._closed_trade_date_from_calendar(cal, now) == freshness.latest_closed_trade_date(now), now


# ─────────────── 降级:打包挂 → 对应 section fallback+error(_section 语义不变) ───────────────
def test_bundle_failure_degrades_matching_sections(monkeypatch):
    counter: list[str] = []
    fake = _dispatch_fake(counter)

    def failing_fetch(sql, params=None):
        if "task_runs" in sql:
            raise RuntimeError("task bundle down")
        return fake(sql, params)

    monkeypatch.setattr(ops, "fetch_all", failing_fetch)
    monkeypatch.setattr(gate, "fetch_all", fake)
    import src.infrastructure.llm_usage_meter as meter

    monkeypatch.setattr(meter, "fetch_all", fake)
    monkeypatch.setattr(ops.config_service, "get_system_tushare_runtime_config", lambda: {})
    monkeypatch.setattr(ops, "get_tushare_runtime_telemetry", lambda: {})
    monkeypatch.setattr(ops, "cache_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "startup_runtime_status", lambda: {})
    monkeypatch.setattr(ops, "worker_heartbeat_snapshot", lambda: {"active_count": 0, "workers": [], "redis_available": False})
    monkeypatch.setattr(ops, "list_jobs", lambda: [])
    monkeypatch.setattr(ops, "_system_health_summary", lambda dashboard, **kw: {"status": "OK", "reasons": [], "signals": {}})

    out = ops._build_ops_dashboard_uncached(hours=24)
    assert out["tasks"]["error"] and out["tasks"]["active"] == []  # 挂的 section 降级+error
    assert out["tasks"]["degraded"] is True  # 回炉②:坏段显式标(错≠空)
    assert out["worker"]["error"] and out["worker"]["degraded"] is True  # task_queue 同源打包 → worker 同降级(粒度耦合·执行记录注明)
    assert "error" not in out["sync"] and "degraded" not in out["sync"]  # 无关 section 不受累
    assert "error" not in out["events"] and "degraded" not in out["events"]


# ─────────────── ⑥ 回炉(2026-07-16):UNION 裸 NULL CAST + degraded 标 ───────────────
# 真库门定罪:五打包(tasks/units/market/events/scheduler)裸 NULL 未 CAST → PG UNION 节点
# 成对累进解析·前两臂同列全 unknown 解析 text·第三臂真实 bigint/jsonb 炸(`UNION types
# text and bigint cannot be matched`);段级降级把错演成空。mock/sqlite 测不住 PG 类型
# 统一 → 本区锁「零裸 NULL」+关键列型;真库 execute smoke=pre-merge DoD(Codex-DB)。
def _capture_bundle_sqls(monkeypatch) -> dict[str, str]:
    import src.infrastructure.llm_usage_meter as meter

    captured: dict[str, str] = {}

    def fake(sql, params=None):
        captured.setdefault(_current[0], sql)
        if _current[0].startswith("market") and "requested_bounds(table_name, ord)" in sql:
            return [
                {
                    "section": "bounds",
                    "ord": None,
                    "table_name": str(table),
                    "earliest_d": date(2020, 1, 1),
                    "latest_d": _D,
                    "earliest_ts": None,
                    "latest_ts": None,
                }
                for table in (params or {}).get("summary_tables", [])
            ]
        return []

    _current = [""]
    monkeypatch.setattr(ops, "fetch_all", fake)
    monkeypatch.setattr(meter, "fetch_all", fake)
    # 小补②:扫描扩到全部打包(不再只五个)——sync_jobs(SELECT * 同构)/progress/llm
    # 原真库 PASS 是臂序巧合(首两臂内恰有真实型),同雷一并排掉。
    for name, call in (
        ("tasks", lambda: ops._fetch_task_runs_bundle(24)),
        ("units", lambda: ops._fetch_sync_units_bundle(24)),
        ("market", lambda: ops._fetch_market_bundle({t for t, _ in ops._MARKET_BOUNDARY_TABLES})),
        # ⑥收尾变体:registry 命中形(latest_d=字面参)与 rawcap 臂形同样进哨兵
        ("market_registry", lambda: ops._fetch_market_bundle(
            {t for t, _ in ops._MARKET_BOUNDARY_TABLES}, {"daily": date(2026, 7, 15)})),
        ("events", lambda: ops._fetch_events_bundle()),
        ("scheduler", lambda: ops._fetch_job_runs_bundle(24)),
        ("sync_jobs", lambda: ops._fetch_sync_jobs_bundle()),
        ("progress", lambda: ops._fetch_sync_progress_bundle(24)),
        ("llm", lambda: meter.llm_usage_budget_summary(hours=24)),
        ("llm_rawcap", lambda: meter.llm_usage_budget_summary_with_rawcap(hours=24, rawcap_task_types=["premarket_summary"])),
        # B-P1-8 ①d:latency_agg 臂变体(dashboard 全开形)同进哨兵
        ("llm_full", lambda: meter.llm_usage_budget_summary_with_rawcap(
            hours=24, rawcap_task_types=["premarket_summary"], include_latency_agg=True)),
        ("meta", lambda: ops._fetch_meta_bundle(["trade_calendar"])),
    ):
        _current[0] = name
        call()
    return captured


def test_all_bundles_have_no_bare_null_placeholders(monkeypatch):
    import re

    sqls = _capture_bundle_sqls(monkeypatch)
    assert set(sqls) == {
        "tasks", "units", "market", "market_registry", "events", "scheduler",
        "sync_jobs", "progress", "llm", "llm_rawcap", "llm_full", "meta",
    }
    for name, sql in sqls.items():
        # \bNULL\b 不匹配 NULLS FIRST/NULLIF(词内无边界);(?!::) 放行已 CAST 的 NULL::type;
        # lookbehind 放行 IS [NOT] NULL 谓词(非占位·不进 UNION 类型统一)
        bare = re.findall(r"(?<!IS )(?<!IS NOT )\bNULL\b(?!::)", sql)
        assert bare == [], f"{name} 打包仍有 {len(bare)} 处裸 NULL(UNION 类型统一会炸)"


def test_bundle_null_casts_carry_real_column_types(monkeypatch):
    sqls = _capture_bundle_sqls(monkeypatch)
    # 抽查真库报错三类别(bigint/jsonb/numeric)+ date/timestamptz/integer 各有代表
    assert "NULL::bigint AS cnt" in sqls["tasks"] and "NULL::timestamptz AS oldest_scheduled_at" in sqls["tasks"]
    assert "NULL::date AS window_start" in sqls["units"] and "NULL::integer AS attempt_count" in sqls["units"]
    assert "NULL::bigint AS rows_est" in sqls["market"] and "NULL::text AS table_name" in sqls["market"]
    assert "NULL::numeric AS avg_return_pct" in sqls["events"] and "NULL::integer AS horizon_days" in sqls["events"]
    assert "NULL::jsonb AS result_payload" in sqls["scheduler"]


def test_section_failure_marks_degraded_not_silent_empty():
    def boom():
        raise RuntimeError("bundle down")

    out = ops._section(boom, {"active": [], "recent": []})
    assert out["degraded"] is True and "bundle down" in out["error"]  # ★错≠空(可观测/可告警)
    assert out["active"] == [] and out["recent"] == []  # fallback shape 保留

    ok = ops._section(lambda: {"active": [1]}, {"active": []})
    assert "degraded" not in ok and "error" not in ok  # 正常路径零噪音(JSON 对拍不受扰)


# ─────────────── ⑥ 收尾(2026-07-16):system_health 两查并入 + market 廉价化 ───────────────
def test_meta_bundle_folds_exists_and_source_health(monkeypatch):
    captured: dict = {}

    def fake(sql, params=None):
        captured["sql"], captured["params"] = sql, params
        return [
            {"section": "exists", "ord": 0, "table_name": "trade_calendar", "present": True},
            {"section": "source_health", "ord": 1, "source_key": "tushare", "category": "market",
             "status": "OK", "label": "Tushare"},
        ]

    monkeypatch.setattr(ops, "fetch_all", fake)
    out = ops._fetch_meta_bundle(["trade_calendar"])
    sql = captured["sql"]
    assert "to_regclass('public.' || t.tbl) IS NOT NULL" in sql  # exists 段=tables_exist_batch 同判
    assert "FROM data_source_health" in sql and sql.count("UNION ALL") == 1  # 一条两段(原 2 条)
    assert "row_number() OVER (ORDER BY category, source_key)" in sql  # list_health 原排序进 ord
    assert [r["table_name"] for r in out["exists"]] == ["trade_calendar"]
    assert out["source_health"][0]["source_key"] == "tushare"


def test_list_health_prefetched_rows_equivalent_assembly():
    from src.services.data_sync.data_source_health_service import list_health

    rows = [
        {"source_key": "north_minute", "category": "market", "status": "OK", "label": "退役源"},
        {"source_key": "tushare", "category": "market", "status": "FAIL", "label": "Tushare",
         "checked_at": datetime(2026, 7, 16, 8, 0), "last_success_at": datetime(2026, 7, 15, 8, 0)},
    ]
    out = list_health(prefetched_rows=rows)
    assert out["summary"]["retired_excluded"] == 1  # RETIRED 过滤同门(F-003 逻辑单一份)
    assert out["summary"]["fail"] == 1 and out["summary"]["total"] == 1
    assert out["results"][0]["source_key"] == "tushare"  # 序列化同径


def test_rawcap_signal_uses_injected_counts_without_query(monkeypatch):
    import src.services.llm.llm_raw_capture_service as rawcap

    monkeypatch.setattr(rawcap.cfg, "LLM_RAW_CAPTURE_ENABLED", True)
    monkeypatch.setattr(rawcap, "fetch_one", lambda *a, **k: pytest.fail("counts 注入后不许再查"))
    out = rawcap.raw_capture_health_signal(counts={"weighted_calls": 3, "captures": 0})
    assert out["status"] == "WARN" and out["state"] == "ENABLED_NOT_CAPTURING"  # 判定逻辑同门
    ok = rawcap.raw_capture_health_signal(counts={"weighted_calls": 3, "captures": 2})
    assert ok["status"] == "OK" and ok["weighted_calls_24h"] == 3


def test_llm_rawcap_arm_shape(monkeypatch):
    import src.infrastructure.llm_usage_meter as meter

    captured: dict = {}
    monkeypatch.setattr(meter, "fetch_all", lambda sql, params=None: captured.update(sql=sql, params=params) or [])
    summary, counts, latency = meter.llm_usage_budget_summary_with_rawcap(hours=24, rawcap_task_types=None)
    assert counts is None and "'rawcap'" not in captured["sql"]  # None=SQL 原形(其余调用方零变)
    assert "weighted_calls" not in captured["sql"]

    monkeypatch.setattr(
        meter, "fetch_all",
        lambda sql, params=None: captured.update(sql=sql, params=params) or [
            {"section": "rawcap", "weighted_calls": 5, "captures": 4},
        ],
    )
    summary, counts, latency = meter.llm_usage_budget_summary_with_rawcap(hours=24, rawcap_task_types=["premarket_summary"])
    sql = captured["sql"]
    assert "'rawcap'" in sql and "FROM llm_calls" in sql and "FROM llm_raw_captures" in sql  # 双计数随臂带出
    assert "INTERVAL '24 hours'" in sql  # 窗口固定 24h(与原 raw_capture_health_signal 语义同)
    assert counts == {"weighted_calls": 5, "captures": 4}
    assert captured["params"]["rawcap_task_types"] == ["premarket_summary"]
    assert summary["today"]["call_count"] == 0  # rawcap 行不泄漏进 summary(shape 零变)


def test_market_bounds_summary_gate_and_fund_registry_shape(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        return [
            {
                "section": "bounds",
                "ord": None,
                "table_name": table,
                "earliest_d": date(2020, 1, idx + 1),
                "latest_d": _D,
                "earliest_ts": None,
                "latest_ts": None,
            }
            for idx, table in enumerate((params or {}).get("summary_tables", []))
        ]

    monkeypatch.setattr(ops, "fetch_all", fake)
    existing = {t for t, _ in ops._MARKET_BOUNDARY_TABLES}
    ops._fetch_market_bundle(existing, {"stock_fund_flow_daily": _D})

    assert len(calls) == 1
    sql, params = calls[0]
    assert "requested_bounds(table_name, ord)" in sql
    assert "state.status = 'READY'" in sql
    assert "MIN(summary.earliest) AS earliest_d" in sql
    assert "MAX(summary.latest) AS latest_d" in sql
    assert "summary_rows = 0 OR NOT summary_valid" in sql
    assert "FROM ts_daily_quotes" not in sql
    assert "FROM ts_daily_basic" not in sql
    assert params["summary_tables"] == ["ts_daily_quotes", "ts_daily_basic"]
    fund_segment = sql.split("'ts_stock_fund_flows'", 1)[1].split("UNION ALL", 1)[0]
    assert "ORDER BY trade_date ASC" in fund_segment
    assert "CAST(:mkt_latest_2 AS date)" in fund_segment
    assert params["mkt_latest_2"] == _D
    event_segment = sql.split("'ts_event_returns'", 1)[1].split("UNION ALL", 1)[0]
    assert "ORDER BY event_time ASC" in event_segment
    assert "ORDER BY event_time DESC" in event_segment
    assert "FROM data_sync_progress" in sql and "GROUP BY dataset" in sql
    assert "timescaledb_information.chunks" in sql


@pytest.mark.parametrize(
    ("state", "returned_summary_tables"),
    [
        ("PENDING", []),
        ("FAILED", []),
        ("missing_state", []),
        ("ready_zero_summary", []),
        ("partial_summary", ["ts_daily_quotes"]),
    ],
)
def test_market_summary_incomplete_uses_one_grouped_bounds_fallback(
    monkeypatch,
    state,
    returned_summary_tables,
):
    calls: list[tuple[str, dict]] = []
    fallback_bounds = {
        "ts_daily_quotes": (date(2010, 1, 1), date(2026, 7, 15)),
        "ts_daily_basic": (date(2011, 1, 1), date(2026, 7, 14)),
    }

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if len(calls) == 1:
            rows = [
                {
                    "section": "datasets",
                    "ord": 1,
                    "dataset": "daily",
                    "earliest": date(2010, 1, 1),
                    "latest": date(2026, 7, 15),
                    "progress_rows": 10,
                },
                {
                    "section": "bounds",
                    "ord": None,
                    "table_name": "ts_stock_fund_flows",
                    "earliest_d": date(2020, 1, 1),
                    "latest_d": date(2026, 7, 15),
                    "earliest_ts": None,
                    "latest_ts": None,
                },
                {
                    "section": "bounds",
                    "ord": None,
                    "table_name": "ts_event_returns",
                    "earliest_d": None,
                    "latest_d": None,
                    "earliest_ts": datetime(2020, 1, 1, tzinfo=timezone.utc),
                    "latest_ts": datetime(2026, 7, 15, tzinfo=timezone.utc),
                },
                {
                    "section": "estimate",
                    "ord": None,
                    "table_name": "ts_daily_quotes",
                    "rows_est": 101,
                },
            ]
            rows.extend(
                {
                    "section": "bounds",
                    "ord": None,
                    "table_name": table,
                    "earliest_d": date(1999, 1, 1),
                    "latest_d": date(1999, 1, 2),
                    "earliest_ts": None,
                    "latest_ts": None,
                }
                for table in returned_summary_tables
            )
            return rows
        return [
            {
                "table_name": table,
                "earliest_d": bounds[0],
                "latest_d": bounds[1],
                "earliest_ts": None,
                "latest_ts": None,
            }
            for table, bounds in fallback_bounds.items()
        ]

    monkeypatch.setattr(ops, "fetch_all", fake)
    existing = {table for table, _ in ops._MARKET_BOUNDARY_TABLES}
    bundle = ops._fetch_market_bundle(existing)

    assert len(calls) == 2, state
    main_sql, main_params = calls[0]
    fallback_sql, fallback_params = calls[1]
    assert main_params["summary_tables"] == ["ts_daily_quotes", "ts_daily_basic"]
    assert "JOIN data_coverage_summary_state state" in main_sql
    assert "state.status = 'READY'" in main_sql
    assert "FROM ts_daily_quotes" not in main_sql
    assert "FROM ts_daily_basic" not in main_sql
    assert "data_sync_progress" in main_sql and "timescaledb_information.chunks" in main_sql
    assert "data_sync_progress" not in fallback_sql
    assert "timescaledb_information.chunks" not in fallback_sql
    assert "data_coverage_summary" not in fallback_sql
    assert fallback_params == {}
    for table in ops._MARKET_SUMMARY_BOUND_TABLES:
        segment = fallback_sql.split(f"'{table}'", 1)[1].split("UNION ALL", 1)[0]
        assert "ORDER BY trade_date ASC LIMIT 1" in segment
        assert "ORDER BY trade_date DESC LIMIT 1" in segment
    bounds = {row["table_name"]: row for row in bundle["bounds"]}
    assert [row["table_name"] for row in bundle["bounds"]] == [
        "ts_daily_quotes", "ts_daily_basic", "ts_stock_fund_flows", "ts_event_returns",
    ]
    for table, (earliest, latest) in fallback_bounds.items():
        assert bounds[table]["earliest_d"] == earliest
        assert bounds[table]["latest_d"] == latest
    assert bundle["datasets"][0]["dataset"] == "daily"
    assert bundle["estimate"][0]["rows_est"] == 101


def _complete_market_bundle_rows(
    *,
    quote_earliest: date = date(2010, 1, 1),
    quote_latest: date = _D,
    basic_earliest: date = date(2011, 1, 1),
    basic_latest: date = date(2026, 7, 14),
) -> list[dict]:
    return [
        {
            "section": "datasets",
            "ord": 1,
            "dataset": "daily",
            "earliest": quote_earliest,
            "latest": quote_latest,
            "progress_rows": 10,
        },
        {
            "section": "bounds",
            "ord": None,
            "table_name": "ts_daily_quotes",
            "earliest_d": quote_earliest,
            "latest_d": quote_latest,
            "earliest_ts": None,
            "latest_ts": None,
        },
        {
            "section": "bounds",
            "ord": None,
            "table_name": "ts_daily_basic",
            "earliest_d": basic_earliest,
            "latest_d": basic_latest,
            "earliest_ts": None,
            "latest_ts": None,
        },
        {
            "section": "bounds",
            "ord": None,
            "table_name": "ts_stock_fund_flows",
            "earliest_d": date(2020, 1, 1),
            "latest_d": date(2026, 7, 13),
            "earliest_ts": None,
            "latest_ts": None,
        },
        {
            "section": "bounds",
            "ord": None,
            "table_name": "ts_event_returns",
            "earliest_d": None,
            "latest_d": None,
            "earliest_ts": datetime(2020, 1, 1, tzinfo=timezone.utc),
            "latest_ts": datetime(2026, 7, 12, tzinfo=timezone.utc),
        },
        {
            "section": "estimate",
            "ord": None,
            "table_name": "ts_daily_quotes",
            "rows_est": 101,
        },
        {
            "section": "estimate",
            "ord": None,
            "table_name": "ts_daily_basic",
            "rows_est": 102,
        },
        {
            "section": "estimate",
            "ord": None,
            "table_name": "ts_stock_fund_flows",
            "rows_est": 103,
        },
        {
            "section": "estimate",
            "ord": None,
            "table_name": "ts_event_returns",
            "rows_est": 104,
        },
    ]


def test_market_summary_main_exception_retries_one_complete_monthly_bundle(monkeypatch, caplog):
    calls: list[tuple[str, dict]] = []

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if len(calls) == 1:
            raise RuntimeError("summary relation unavailable")
        return _complete_market_bundle_rows()

    monkeypatch.setattr(ops, "fetch_all", fake)
    existing = {table for table, _ in ops._MARKET_BOUNDARY_TABLES}
    bundle = ops._fetch_market_bundle(existing)
    out = ops._market_boundary_from_bundle(bundle, existing)

    assert len(calls) == 2
    main_sql, main_params = calls[0]
    monthly_sql, monthly_params = calls[1]
    assert main_params == monthly_params
    assert main_params["summary_tables"] == ["ts_daily_quotes", "ts_daily_basic"]
    assert "LEFT JOIN data_coverage_summary summary" in main_sql
    assert "LEFT JOIN data_coverage_monthly_summary summary" in monthly_sql
    assert "LEFT JOIN data_coverage_summary summary" not in monthly_sql
    assert "FROM data_sync_progress" in monthly_sql
    assert "timescaledb_information.chunks" in monthly_sql
    assert "FROM ts_daily_quotes" not in monthly_sql
    assert "FROM ts_daily_basic" not in monthly_sql
    assert set(bundle) == {"datasets", "bounds", "estimate"}
    assert bundle["datasets"] and bundle["bounds"] and bundle["estimate"]
    assert [row["table_name"] for row in out["table_counts"]] == [
        table for table, _ in ops._MARKET_BOUNDARY_TABLES
    ]
    assert [(row["earliest"], row["latest"], row["rows"]) for row in out["table_counts"]] == [
        (date(2010, 1, 1), _D, 101),
        (date(2011, 1, 1), date(2026, 7, 14), 102),
        (date(2020, 1, 1), date(2026, 7, 13), 103),
        (
            datetime(2020, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 7, 12, tzinfo=timezone.utc),
            104,
        ),
    ]
    assert "trying monthly summary" in caplog.text

    import re

    assert re.findall(r"(?<!IS )(?<!IS NOT )\bNULL\b(?!::)", monthly_sql) == []


@pytest.mark.parametrize(
    ("state", "returned_monthly_tables"),
    [
        ("PENDING", []),
        ("FAILED", []),
        ("missing_state", []),
        ("ready_zero_monthly", []),
        ("partial_monthly", ["ts_daily_quotes"]),
    ],
)
def test_market_monthly_incomplete_uses_one_complete_physical_bundle(
    monkeypatch,
    state,
    returned_monthly_tables,
):
    calls: list[tuple[str, dict]] = []
    physical_rows = _complete_market_bundle_rows(
        quote_earliest=date(2005, 1, 1),
        basic_earliest=date(2006, 1, 1),
    )

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if len(calls) == 1:
            raise RuntimeError("final summary unavailable")
        if len(calls) == 2:
            rows = [
                row
                for row in _complete_market_bundle_rows()
                if row.get("section") != "bounds"
                or row.get("table_name") not in ops._MARKET_SUMMARY_BOUND_TABLES
            ]
            rows.extend(
                {
                    "section": "bounds",
                    "ord": None,
                    "table_name": table,
                    "earliest_d": date(1999, 1, 1),
                    "latest_d": date(1999, 1, 2),
                    "earliest_ts": None,
                    "latest_ts": None,
                }
                for table in returned_monthly_tables
            )
            return rows
        return physical_rows

    monkeypatch.setattr(ops, "fetch_all", fake)
    existing = {table for table, _ in ops._MARKET_BOUNDARY_TABLES}
    bundle = ops._fetch_market_bundle(existing)

    assert len(calls) == 3, state
    monthly_sql, monthly_params = calls[1]
    physical_sql, physical_params = calls[2]
    assert monthly_params["summary_tables"] == ["ts_daily_quotes", "ts_daily_basic"]
    assert "JOIN data_coverage_summary_state state" in monthly_sql
    assert "state.status = 'READY'" in monthly_sql
    assert "LEFT JOIN data_coverage_monthly_summary summary" in monthly_sql
    assert "summary_rows = 0 OR NOT summary_valid" in monthly_sql
    assert "FROM ts_daily_quotes" not in monthly_sql
    assert "FROM ts_daily_basic" not in monthly_sql
    assert "data_coverage_summary" not in physical_sql
    assert "FROM data_sync_progress" in physical_sql
    assert "timescaledb_information.chunks" in physical_sql
    assert "FROM ts_daily_quotes" in physical_sql
    assert "FROM ts_daily_basic" in physical_sql
    assert "summary_tables" not in physical_params
    assert set(bundle) == {"datasets", "bounds", "estimate"}
    bounds = {row["table_name"]: row for row in bundle["bounds"]}
    assert bounds["ts_daily_quotes"]["earliest_d"] == date(2005, 1, 1)
    assert bounds["ts_daily_basic"]["earliest_d"] == date(2006, 1, 1)
    assert all(row.get("earliest_d") != date(1999, 1, 1) for row in bundle["bounds"])


def test_market_monthly_query_exception_uses_complete_physical_bundle(monkeypatch, caplog):
    calls: list[tuple[str, dict]] = []

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if len(calls) == 1:
            raise RuntimeError("final summary unavailable")
        if len(calls) == 2:
            raise RuntimeError("monthly summary unavailable")
        return _complete_market_bundle_rows()

    monkeypatch.setattr(ops, "fetch_all", fake)
    bundle = ops._fetch_market_bundle({table for table, _ in ops._MARKET_BOUNDARY_TABLES})

    assert len(calls) == 3
    assert "LEFT JOIN data_coverage_monthly_summary summary" in calls[1][0]
    assert "data_coverage_summary" not in calls[2][0]
    assert set(bundle) == {"datasets", "bounds", "estimate"}
    assert "monthly summary bounds failed" in caplog.text


def test_market_complete_physical_failure_propagates(monkeypatch):
    calls: list[str] = []

    def fake(sql, params=None):
        calls.append(sql)
        if len(calls) == 1:
            raise RuntimeError("final summary unavailable")
        if len(calls) == 2:
            raise RuntimeError("monthly summary unavailable")
        raise RuntimeError("physical market bundle unavailable")

    monkeypatch.setattr(ops, "fetch_all", fake)

    with pytest.raises(RuntimeError, match="physical market bundle unavailable"):
        ops._fetch_market_bundle({"ts_daily_quotes", "ts_daily_basic"})

    assert len(calls) == 3
    assert "LEFT JOIN data_coverage_monthly_summary summary" in calls[1]
    assert "data_coverage_summary" not in calls[2]


@pytest.mark.parametrize("eligible_table", ops._MARKET_SUMMARY_BOUND_TABLES)
def test_market_primary_exception_monthly_uses_actual_single_eligible(monkeypatch, eligible_table):
    calls: list[tuple[str, dict]] = []

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        if len(calls) == 1:
            raise RuntimeError("final summary unavailable")
        return [
            {
                "section": "bounds",
                "ord": None,
                "table_name": eligible_table,
                "earliest_d": date(2020, 1, 1),
                "latest_d": _D,
                "earliest_ts": None,
                "latest_ts": None,
            },
            {
                "section": "estimate",
                "ord": None,
                "table_name": eligible_table,
                "rows_est": 10,
            },
        ]

    monkeypatch.setattr(ops, "fetch_all", fake)
    bundle = ops._fetch_market_bundle({eligible_table})

    assert len(calls) == 2
    assert calls[1][1]["summary_tables"] == [eligible_table]
    assert calls[1][1]["tables"] == [eligible_table]
    assert "LEFT JOIN data_coverage_monthly_summary summary" in calls[1][0]
    assert bundle["bounds"][0]["table_name"] == eligible_table


@pytest.mark.parametrize("eligible_table", ops._MARKET_SUMMARY_BOUND_TABLES)
def test_market_summary_gate_uses_only_actual_existing_eligible_table(monkeypatch, eligible_table):
    calls: list[tuple[str, dict]] = []

    def fake(sql, params=None):
        calls.append((sql, params or {}))
        return [{
            "section": "bounds",
            "ord": None,
            "table_name": eligible_table,
            "earliest_d": date(2020, 1, 1),
            "latest_d": _D,
            "earliest_ts": None,
            "latest_ts": None,
        }]

    monkeypatch.setattr(ops, "fetch_all", fake)
    bundle = ops._fetch_market_bundle({eligible_table})

    assert len(calls) == 1
    sql, params = calls[0]
    assert params["summary_tables"] == [eligible_table]
    other = next(table for table in ops._MARKET_SUMMARY_BOUND_TABLES if table != eligible_table)
    assert other not in params["tables"]
    assert f"FROM {eligible_table}" not in sql
    assert bundle["bounds"][0]["table_name"] == eligible_table


def test_market_bundle_without_eligible_tables_skips_summary_and_fallback(monkeypatch):
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        ops,
        "fetch_all",
        lambda sql, params=None: calls.append((sql, params or {})) or [],
    )

    ops._fetch_market_bundle({"ts_stock_fund_flows", "ts_event_returns"})

    assert len(calls) == 1
    sql, params = calls[0]
    assert "data_coverage_summary" not in sql
    assert "summary_tables" not in params
    assert "FROM ts_stock_fund_flows" in sql
    assert "FROM ts_event_returns" in sql
