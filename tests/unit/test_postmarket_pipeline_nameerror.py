"""BE-014-FIX · 盘后派生链 NameError 修复:pipeline step 走 registry 查找(消跨模块符号耦合)。

① 两 pipeline 每个 step task_type 都已注册;② 端到端跑两条 pipeline 无 NameError、step 顺序/payload 不变;
③ 未注册 step 抛安全的 child failure(不静默、不泄漏内部细节)。无真库(stub handler + 短路 progress/cancel)。
"""
from __future__ import annotations

import pytest

import src.services.data_sync.task_handlers  # noqa: F401 - 触发全 parts 注册(market/events/snapshots…)
import src.services.task_handler_parts.events as events
import src.services.task_handler_parts.snapshots as snap
from src.services.task_handler_parts.registry import get_task_handler

pytestmark = pytest.mark.unit

RESEARCH_STEPS = [
    "factor.snapshot_backfill",
    "market.regime_snapshot",
    "data.coverage_snapshot",
    "data.coverage_summary_refresh",
    "market.daily_returns_refresh",
    "factor.validation_refresh",
]
EVENT_STEPS = ["event.validation_backfill", "event.study_snapshot"]


def test_all_pipeline_step_handlers_registered():
    # 跨模块符号(market.py/events.py)也在 → registry 单一真相齐全
    for name in RESEARCH_STEPS + EVENT_STEPS:
        assert get_task_handler(name) is not None, f"step handler not registered: {name}"


def test_event_validation_registered_handler_preserves_running_cancellation(monkeypatch):
    captured: dict = {}

    def cancelled_backfill(*args, progress_callback=None, cancel_check=None, **kwargs):
        captured["kwargs"] = kwargs
        assert cancel_check is not None and cancel_check() is False
        assert progress_callback is not None
        progress_callback(1, 2, "validating one impact")
        return {"cancelled": True, "checked": 1, "stage": "during validation"}

    monkeypatch.setattr(events, "backfill_event_validation_history", cancelled_backfill)
    monkeypatch.setattr(events, "task_checkpoint", lambda stage: None)
    monkeypatch.setattr(events, "is_task_cancellation_requested", lambda task_id: False)
    monkeypatch.setattr(
        events,
        "_task_progress_callback",
        lambda task_id: lambda current, total, stage: captured.update(
            progress=(current, total, stage)
        ),
    )
    monkeypatch.setattr(
        events,
        "mark_task_cancelled",
        lambda task_id, *, result: captured.update(cancelled=(task_id, result)),
    )

    handler = get_task_handler("event.validation_backfill")
    assert handler is events._event_validation_backfill_task
    out = handler(
        41,
        {"days": 31, "limit": 120, "max_symbols": 4, "sync_quotes": False, "force": True},
    )

    assert captured["kwargs"] == {
        "days": 31,
        "limit": 120,
        "max_symbols": 4,
        "sync_quotes": False,
        "force": True,
        "workers": None,
        "task_run_id": 41,
        "checkpoint": events.task_checkpoint,
    }
    assert captured["progress"] == (1, 2, "validating one impact")
    assert captured["cancelled"][0] == 41
    assert captured["cancelled"][1]["cancelled"] is True
    assert captured["cancelled"][1]["checked"] == 1
    assert out["cancelled"] is True
    assert out["result"]["checked"] == 1


def _patch_pipeline_env(monkeypatch, calls: list):
    """stub:handler 记录调用、progress/cancel 短路(不碰真库)。"""
    def _stub_handler(name):
        def _run(task_id, payload):
            calls.append((name, dict(payload)))
            return {"ok": True, "step": name}
        return _run

    monkeypatch.setattr(snap, "get_task_handler", _stub_handler)
    monkeypatch.setattr(snap, "is_task_cancellation_requested", lambda task_id: False)
    monkeypatch.setattr(snap, "update_task_progress", lambda *a, **k: None)
    monkeypatch.setattr(snap, "mark_task_cancelled", lambda *a, **k: None)


def test_research_pipeline_runs_all_steps_no_nameerror(monkeypatch):
    calls: list = []
    _patch_pipeline_env(monkeypatch, calls)
    payload = {"factor_snapshot": {"tag": "F"}, "market_regime_snapshot": {"force_refresh": False}}
    out = snap._postmarket_research_snapshot_pipeline_task(1, payload)
    assert out["ok"] is True and out["step_count"] == 6  # 跑到底、无 NameError
    assert [name for name, _ in calls] == RESEARCH_STEPS  # 顺序不变
    assert calls[0][1] == {"tag": "F"}  # factor_snapshot payload 透传第一步
    assert calls[1][1] == {"force_refresh": False}  # regime payload 透传


def test_event_pipeline_runs_all_steps_no_nameerror(monkeypatch):
    calls: list = []
    _patch_pipeline_env(monkeypatch, calls)
    out = snap._postmarket_event_pipeline_task(2, {"event_validation": {"tag": "V"}})
    assert out["ok"] is True and out["step_count"] == 2
    assert [name for name, _ in calls] == EVENT_STEPS
    assert calls[0][1] == {"tag": "V"}  # event_validation payload 透传第一步
    assert calls[1][1] == {"window_days": 365, "force_refresh": True}  # study 默认 payload


def test_pipeline_unregistered_step_raises(monkeypatch):
    monkeypatch.setattr(snap, "get_task_handler", lambda name: None)
    monkeypatch.setattr(snap, "is_task_cancellation_requested", lambda task_id: False)
    monkeypatch.setattr(snap, "update_task_progress", lambda *a, **k: None)
    with pytest.raises(snap.ChildTaskFailed, match=r"Reference: TASK-ERR-"):
        snap._run_pipeline_steps(9, [("nonexistent.step", {})])
