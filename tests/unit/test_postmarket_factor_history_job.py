"""task#11 ②' · B 上调度 — 独立 job_postmarket_factor_history。

factor_history_summary 的 IC/own-history 只读 source='factor_history_asof'(B);B 此前无调度(仅手动)→ 滞后。
每日调度 B(backfill_factor_history_asof)→ IC 新鲜源 + ①删后 PIT 重填正源。B 不依赖 daily_returns、gate 仅需
synced datasets,故独立 job(缺口① RM 套路)、不挂 pipeline。不动因子计算、无差分台;挂 Codex 真库门。
"""
from __future__ import annotations

import pytest

from src.schedulers import jobs as scheduler_jobs

pytestmark = pytest.mark.unit


def _ready_gate() -> dict:
    return {
        "kind": "postmarket_followup_gate",
        "should_queue": True,
        "reason": "ready",
        "target_trade_date": "2026-06-26",
        "idempotency_suffix": "2026-06-26",
    }


def test_job_enqueues_factor_history_backfill_when_gate_ready(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", lambda args, *, required_datasets=None: _ready_gate())
    monkeypatch.setattr(scheduler_jobs, "_enqueue_scheduler_task", lambda **kwargs: captured.update(kwargs) or {"queued": True})

    result = scheduler_jobs.job_postmarket_factor_history({"days_back": 5, "max_symbols": 10000})

    assert result == {"queued": True}
    assert captured["task_type"] == "factor.history_backfill"
    # 滚动窗:start = target - days_back(自愈漏日、幂等 UPSERT);end = target
    assert captured["payload"] == {"start_date": "2026-06-21", "end_date": "2026-06-26", "max_symbols": 10000}
    assert captured["idempotency_key"] == "scheduler:postmarket_factor_history:2026-06-26"
    assert captured["max_retries"] == 1
    assert captured["timeout_seconds"] == 3600


def test_job_days_back_zero_is_single_day(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", lambda args, *, required_datasets=None: _ready_gate())
    monkeypatch.setattr(scheduler_jobs, "_enqueue_scheduler_task", lambda **kwargs: captured.update(kwargs) or {"queued": True})

    scheduler_jobs.job_postmarket_factor_history({"days_back": 0})

    assert captured["payload"]["start_date"] == "2026-06-26" == captured["payload"]["end_date"]


def test_job_skips_when_gate_not_ready(monkeypatch):
    not_ready = {"skipped": True, "should_queue": False, "reason": "required_market_data_lag", "stale_datasets": ["adj_factors"]}
    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", lambda args, *, required_datasets=None: not_ready)
    monkeypatch.setattr(scheduler_jobs, "_enqueue_scheduler_task", lambda **kwargs: pytest.fail("must not enqueue when gate not ready"))

    assert scheduler_jobs.job_postmarket_factor_history({}) is not_ready


def test_job_gate_requires_synced_datasets_not_daily_returns(monkeypatch):
    # B 读 raw quotes/basic/adj、不依赖 daily_returns → gate 只需 synced datasets(全 gate 可见)
    seen: dict = {}

    def fake_gate(args, *, required_datasets=None):
        seen["required_datasets"] = required_datasets
        return {"should_queue": False, "reason": "before_ready_window"}

    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", fake_gate)
    scheduler_jobs.job_postmarket_factor_history({})

    assert seen["required_datasets"] == ["daily", "daily_basic", "adj_factors"]
    assert "daily_returns" not in seen["required_datasets"]


def test_register_default_jobs_registers_postmarket_factor_history(monkeypatch):
    registered: list = []
    monkeypatch.setattr(scheduler_jobs, "register_job", lambda job: registered.append(job))

    names = scheduler_jobs.register_default_jobs()

    assert "postmarket_factor_history" in names
    job = next(j for j in registered if j.name == "postmarket_factor_history")
    assert job.handler is scheduler_jobs.job_postmarket_factor_history
    assert (job.cron_hour, job.cron_minute) == (23, 0)  # 错峰 pipeline 21:00 / RM 22:30
    assert job.cron_weekdays == (0, 1, 2, 3, 4) and job.skip_holidays is True
    assert job.args.get("days_back") == 5 and job.args.get("timeout_seconds") == 3600
