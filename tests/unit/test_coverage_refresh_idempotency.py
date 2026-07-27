"""BE-017(2026-07-16):coverage 刷新永久失效——system_routes 固定永久 idempotency_key
兜底(`or "data-coverage-snapshot:global:v1"`)使首次 succeeded 后所有 POST 永远复用旧
终态任务(create_task_run :77 idempotency 命中优先·终态直接返 existing)→ snapshot
永不再刷新。修=删兜底+policy 挂 concurrency_key(仅 queued/running 单飞·终态放行·
运行中复用活任务=正确防抖)。②同族清扫判定见执行记录。无真库无网。"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


# ─────────────── ① route 层:永久键兜底死法 ───────────────
def test_route_passes_no_permanent_fallback_key(monkeypatch):
    import src.api.system_routes as routes

    captured: dict = {}

    class FakeTask(dict):
        pass

    def fake_create(**kwargs):
        captured.update(kwargs)
        return FakeTask({"id": 1, "status": "queued"})

    monkeypatch.setattr(routes, "create_task_run", fake_create)
    monkeypatch.setattr(routes, "enqueue_task_run", lambda task_id: {"queued": True})
    monkeypatch.setattr(routes, "get_task_run", lambda task_id: {"id": 1, "status": "queued"})

    class Payload:
        force_refresh = True
        idempotency_key = None

    routes.data_sync_coverage_snapshot_async(Payload(), _=None)
    assert captured["idempotency_key"] is None  # ★无兜底(防抖归 concurrency_key)
    assert captured["task_type"] == "data.coverage_snapshot"

    class PayloadExplicit:
        force_refresh = False
        idempotency_key = "user-supplied-key"

    routes.data_sync_coverage_snapshot_async(PayloadExplicit(), _=None)
    assert captured["idempotency_key"] == "user-supplied-key"  # 显式键仍尊重(调用方自担)


def test_permanent_fallback_string_eradicated_from_source():
    import inspect

    import src.api.system_routes as routes

    src = inspect.getsource(routes)
    assert "data-coverage-snapshot:global:v1" not in src.replace("# ", "")  # 死法(注释里的引用除外需真删——直接断言全文)
    assert 'or "data-coverage-snapshot' not in src  # 兜底形不复存在


# ─────────────── ② policy:concurrency_key 挂上 ───────────────
def test_coverage_snapshot_policy_carries_stable_concurrency_key():
    from src.services.data_sync.task_execution_policy import (
        ConcurrencyKeyContext,
        get_task_execution_policy,
    )

    policy = get_task_execution_policy("data.coverage_snapshot")
    ctx = ConcurrencyKeyContext(
        task_type="data.coverage_snapshot", payload={"force_refresh": True},
        created_by_user_id=1, account_id=None, idempotency_key=None,
    )
    key1 = policy.concurrency_key(ctx)
    assert key1 and key1.startswith("data.coverage_snapshot:")  # 键在且含 task_type(基数自然区分)
    ctx2 = ConcurrencyKeyContext(
        task_type="data.coverage_snapshot", payload={"force_refresh": False},
        created_by_user_id=9, account_id=7, idempotency_key="x",
    )
    assert policy.concurrency_key(ctx2) == key1  # global 单飞:与 payload/用户无关=恒同键


# ─────────────── ③ create_task_run 流:终态放行/运行中复用 ───────────────
def _wire_creation(monkeypatch, *, active_row):
    import src.services.data_sync.task_run_creation_service as creation

    captured: dict = {}
    monkeypatch.setattr(creation, "get_task_run_by_idempotency_key", lambda key: pytest.fail("无 idempotency_key 不许查"))
    monkeypatch.setattr(creation, "get_active_task_run_by_concurrency_key", lambda key: active_row)
    monkeypatch.setattr(creation, "existing_task_matches_fingerprint", lambda existing, fp: True)

    class FakeFlight:
        acquired = False

        def metadata(self, **kw):
            return {}

    monkeypatch.setattr(creation, "acquire_task_flight", lambda key, ttl_seconds: FakeFlight())
    monkeypatch.setattr(creation, "release_task_flight", lambda flight: None)
    monkeypatch.setattr(
        creation, "fetch_one_returning",
        lambda sql, params=None: captured.update(insert_params=params) or {"id": 99, "status": "queued", **(params or {})},
    )
    return captured


def test_terminal_state_allows_brand_new_task(monkeypatch):
    from src.services.data_sync.task_run_creation_service import create_task_run

    captured = _wire_creation(monkeypatch, active_row=None)  # 首个已 succeeded=无活跃行
    task = create_task_run(task_type="data.coverage_snapshot", payload={"force_refresh": True}, idempotency_key=None)
    assert task.created is True and task["id"] == 99  # ★终态后再 POST=真·新任务(刷新不再永久失效)
    assert captured["insert_params"]["idempotency_key"] is None
    assert str(captured["insert_params"]["concurrency_key"]).startswith("data.coverage_snapshot:")


def test_running_reuses_active_task_as_debounce(monkeypatch):
    from src.services.data_sync.task_run_creation_service import create_task_run

    active = {"id": 42, "status": "running", "task_type": "data.coverage_snapshot"}
    _wire_creation(monkeypatch, active_row=active)
    task = create_task_run(task_type="data.coverage_snapshot", payload={"force_refresh": True}, idempotency_key=None)
    assert task.created is False and task["id"] == 42  # ★运行中重复点=复用活任务(existing id=正确防抖)
    assert task.reuse_reason == "single_flight_active"
