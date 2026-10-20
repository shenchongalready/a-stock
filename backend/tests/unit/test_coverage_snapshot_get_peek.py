"""OPS-PERF 孪生修(2026-07-17):GET /admin/data-sync/coverage-snapshot 空态同步 45s——
get_data_coverage_snapshot 冷径(get_or_set_json miss)同步跑精确审计=strategy 端点当初
引入 peek 的同一坑·本端点漏改。修:①peek-only(空态 {snapshot:null, refresh_hint}·
绝不同步算);②force_refresh=请求刷新非等待刷新(转异步返 task id)。无真库无网。"""
from __future__ import annotations

import pytest

import src.api.system_routes as routes

pytestmark = pytest.mark.unit


# ─────────────── ① 空态:零计算零写 ───────────────
def test_empty_state_returns_hint_never_computes(monkeypatch):
    monkeypatch.setattr(routes, "peek_data_coverage_snapshot", lambda: None)
    monkeypatch.setattr(
        "src.services.data_sync.data_coverage_snapshot_service.refresh_data_coverage_snapshot",
        lambda: pytest.fail("空态绝不同步算(45s 坑死法)"),
    )
    monkeypatch.setattr(
        "src.services.data_sync.data_coverage_snapshot_service.get_data_coverage_snapshot",
        lambda **kw: pytest.fail("peek-only:get_or_set_json 冷径同步 refresh 不许再走"),
    )
    out = routes.data_sync_coverage_snapshot(force_refresh=False, _=None)
    assert out["data"] == {"snapshot": None, "refresh_hint": "POST /admin/data-sync/coverage-snapshot/async"}
    assert "trigger async refresh" in out["message"]


# ─────────────── 有快照:原样返回(shape 零变) ───────────────
def test_existing_snapshot_returned_verbatim(monkeypatch):
    snap = {"generated_at": "2026-07-17T07:00:00+00:00", "datasets": [{"key": "daily"}]}
    monkeypatch.setattr(routes, "peek_data_coverage_snapshot", lambda: snap)
    out = routes.data_sync_coverage_snapshot(force_refresh=False, _=None)
    assert out["data"] == snap  # 有快照径响应 shape 零变(前端无感)
    assert out["message"] == "data coverage snapshot loaded"


# ─────────────── ② force_refresh 转异步(请求刷新非等待刷新) ───────────────
def test_force_refresh_delegates_to_async_task(monkeypatch):
    captured: dict = {}

    class FakeTask(dict):
        pass

    monkeypatch.setattr(
        routes, "create_task_run",
        lambda **kw: captured.update(kw) or FakeTask({"id": 9, "status": "queued"}),
    )
    monkeypatch.setattr(routes, "enqueue_task_run", lambda tid: {"queued": True})
    monkeypatch.setattr(routes, "get_task_run", lambda tid: {"id": 9, "status": "queued"})
    monkeypatch.setattr(
        "src.services.data_sync.data_coverage_snapshot_service.refresh_data_coverage_snapshot",
        lambda: pytest.fail("force_refresh 也不许同步算"),
    )
    out = routes.data_sync_coverage_snapshot(force_refresh=True, _=None)
    assert captured["task_type"] == "data.coverage_snapshot"  # 转发既有异步任务
    assert captured["payload"] == {"force_refresh": True}
    assert out["data"]["task"]["id"] == 9  # 返 task id(语义=请求刷新非等待刷新)
