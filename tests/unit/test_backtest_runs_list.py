"""BE-HANDOFF-008 回测历史列表端点(A 型纯逻辑、无真库)。

三层守卫:
- store(mock session):list_backtest_runs 加 OFFSET、count_backtest_runs 出 COUNT(*)、ts_code 大写。
- service(mock store):分页摘要投影(只暴露摘要、不泄 metadata/ingest_batch_id/source/wins)、total 正确、
  ts_code 大写归一、status≠completed 诚实返空(不打 store)、空态。
- endpoint(mock service):Query 透传 service(ts_code/status/limit/offset)、success_response 信封。
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest

from src.api import quant_routes
from src.repositories import timescale_analytics_store as store_mod
from src.repositories.timescale_analytics_store import TimescaleAnalyticsStore
from src.services.stock import quant_backtest_service as svc

pytestmark = pytest.mark.unit


# ── store 层:mock session 截 SQL/params ──
class _FakeResult:
    def __init__(self, *, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def scalar_one(self):
        return self._scalar


class _FakeSession:
    def __init__(self, capture: list, result: _FakeResult):
        self._capture = capture
        self._result = result

    def execute(self, statement, params):
        self._capture.append((str(statement), dict(params)))
        return self._result


def _patch_session(monkeypatch, capture, result):
    @contextmanager
    def _scope():
        yield _FakeSession(capture, result)

    monkeypatch.setattr(store_mod, "session_scope", _scope)


def test_store_list_backtest_runs_applies_limit_offset_and_uppercases(monkeypatch):
    cap: list = []
    _patch_session(monkeypatch, cap, _FakeResult(rows=[{"run_id": "r1"}]))
    out = TimescaleAnalyticsStore().list_backtest_runs(ts_code="000001.sz", limit=5, offset=10)
    sql, params = cap[0]
    assert "LIMIT :limit OFFSET :offset" in sql
    assert params["limit"] == 5 and params["offset"] == 10
    assert params["ts_code"] == "000001.SZ"  # 大写归一
    assert out == [{"run_id": "r1"}]


def test_store_count_backtest_runs_counts_with_same_where(monkeypatch):
    cap: list = []
    _patch_session(monkeypatch, cap, _FakeResult(scalar=42))
    total = TimescaleAnalyticsStore().count_backtest_runs(ts_code="000001.sz")
    sql, params = cap[0]
    assert "COUNT(*)" in sql and "ts_code = :ts_code" in sql
    assert "OFFSET" not in sql and "LIMIT" not in sql  # count 不带分页
    assert params["ts_code"] == "000001.SZ"
    assert total == 42


def test_store_count_backtest_runs_no_filter_returns_zero_on_none(monkeypatch):
    cap: list = []
    _patch_session(monkeypatch, cap, _FakeResult(scalar=None))
    assert TimescaleAnalyticsStore().count_backtest_runs() == 0
    sql, params = cap[0]
    assert "WHERE" not in sql and params == {}


# ── service 层:mock store ──
_FULL_ROW = {
    "run_id": "r1",
    "run_at": "2026-06-30T00:00:00",
    "ts_code": "000001.SZ",
    "strategy": "ma_cross",
    "params": {"fast": 5, "slow": 20},
    "start_date": "2021-01-04",
    "end_date": "2026-06-16",
    "samples": 100,
    "trades": 8,
    "wins": 5,
    "win_rate": 0.625,
    "total_return": 0.42,
    "annual_return": 0.08,
    "max_drawdown": -0.15,
    "sharpe": 1.3,
    "final_equity": 1_420_000.0,
    "source": "internal",
    "metadata": {"big": "blob" * 100, "validation": {}},
    "ingest_batch_id": "batch-xyz",
}
_SUMMARY_KEYS = {
    "run_id", "run_at", "ts_code", "strategy", "params", "start_date", "end_date",
    "samples", "trades", "win_rate", "total_return", "annual_return", "max_drawdown",
    "sharpe", "final_equity",
}


def _patch_store(monkeypatch, *, rows, total, capture=None):
    def _list(**kwargs):
        if capture is not None:
            capture["list"] = kwargs
        return rows

    def _count(**kwargs):
        if capture is not None:
            capture["count"] = kwargs
        return total

    monkeypatch.setattr(svc._ANALYTICS_STORE, "list_backtest_runs", _list)
    monkeypatch.setattr(svc._ANALYTICS_STORE, "count_backtest_runs", _count)


def test_service_page_projects_summary_only_no_blob(monkeypatch):
    _patch_store(monkeypatch, rows=[dict(_FULL_ROW)], total=7)
    page = svc.list_backtest_runs_page(ts_code="000001.SZ", limit=5, offset=0)
    assert page["total"] == 7 and page["limit"] == 5 and page["offset"] == 0
    row = page["rows"][0]
    assert set(row.keys()) == _SUMMARY_KEYS
    for leaked in ("metadata", "ingest_batch_id", "source", "wins"):
        assert leaked not in row  # 大 blob / 内部列不外泄
    assert row["win_rate"] == 0.625 and row["samples"] == 100 and row["params"] == {"fast": 5, "slow": 20}


def test_service_page_uppercases_ts_code_and_passes_paging(monkeypatch):
    cap: dict = {}
    _patch_store(monkeypatch, rows=[], total=0, capture=cap)
    svc.list_backtest_runs_page(ts_code="000001.sz", limit=15, offset=30)
    assert cap["list"]["ts_code"] == "000001.SZ"
    assert cap["list"]["limit"] == 15 and cap["list"]["offset"] == 30
    assert cap["count"]["ts_code"] == "000001.SZ"


def test_service_page_total_and_empty_state(monkeypatch):
    _patch_store(monkeypatch, rows=[], total=0)
    page = svc.list_backtest_runs_page()
    assert page == {"rows": [], "total": 0, "limit": 20, "offset": 0}


def test_service_page_status_non_completed_returns_empty_without_query(monkeypatch):
    def _boom(**kwargs):
        raise AssertionError("status≠completed 不应打 store")

    monkeypatch.setattr(svc._ANALYTICS_STORE, "list_backtest_runs", _boom)
    monkeypatch.setattr(svc._ANALYTICS_STORE, "count_backtest_runs", _boom)
    page = svc.list_backtest_runs_page(status="running", limit=10, offset=5)
    assert page == {"rows": [], "total": 0, "limit": 10, "offset": 5}  # 诚实空、保留分页回显


def test_service_page_status_completed_queries_store(monkeypatch):
    _patch_store(monkeypatch, rows=[dict(_FULL_ROW)], total=3)
    page = svc.list_backtest_runs_page(status="Completed")  # 大小写不敏感
    assert page["total"] == 3 and len(page["rows"]) == 1


# ── endpoint 层:mock service,TestClient 挂裸 app(绕全局 auth 中间件、走真 Query 解析) ──
def _client(monkeypatch, cap):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(
        quant_routes,
        "list_backtest_runs_page",
        lambda **kw: cap.update(kw) or {"rows": [], "total": kw.get("_total", 0), "limit": kw["limit"], "offset": kw["offset"]},
    )
    # CA3 BE-P0-01 适配:list 挂 current_user 后测试注入普通用户(白名单亦桩=不进 DB)
    monkeypatch.setattr(quant_routes, "list_user_backtest_run_ids", lambda uid: ["r-test"])
    app = FastAPI()
    app.include_router(quant_routes.router)

    class _U:
        id = 7
        is_admin = False

    from src.api.auth_dependencies import current_user as _dep

    app.dependency_overrides[_dep] = lambda: _U()
    return TestClient(app)


def test_endpoint_defaults_and_passthrough(monkeypatch):
    cap: dict = {}
    client = _client(monkeypatch, cap)
    # 默认
    r = client.get("/quant/backtest/runs")
    assert r.status_code == 200
    assert cap == {"ts_code": None, "status": None, "limit": 20, "offset": 0, "run_ids": ["r-test"]}  # CA3:非 admin 带白名单
    body = r.json()
    assert body["success"] is True and body["data"]["limit"] == 20 and body["data"]["offset"] == 0
    # ts_code 过滤 + 分页 offset/limit + status 透传 service
    client.get("/quant/backtest/runs?ts_code=000001.SZ&status=completed&limit=5&offset=10")
    assert cap == {"ts_code": "000001.SZ", "status": "completed", "limit": 5, "offset": 10, "run_ids": ["r-test"]}


def test_endpoint_query_validation(monkeypatch):
    client = _client(monkeypatch, {})
    assert client.get("/quant/backtest/runs?limit=101").status_code == 422  # le=100
    assert client.get("/quant/backtest/runs?limit=0").status_code == 422    # ge=1
    assert client.get("/quant/backtest/runs?offset=-1").status_code == 422  # ge=0
