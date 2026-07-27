"""缺口① · RM 每日盘后调度 — 独立 job_postmarket_risk_model（候选 B）。

RM daily_backfill 走 bulk 路径读 raw ts_daily_quotes/ts_adj_factors/ts_daily_basic/financial_*（内存算收益），
**不依赖 daily_returns**（已验），故独立成 job、gate 仅需 synced datasets（daily/daily_basic/adj_factors）、
失败隔离、独立 timeout，不挂进 research_snapshot_pipeline 吃 9000s 耦合。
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


def test_job_enqueues_daily_backfill_when_gate_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", lambda args, *, required_datasets=None: _ready_gate())
    monkeypatch.setattr(scheduler_jobs, "_enqueue_scheduler_task", lambda **kwargs: captured.update(kwargs) or {"queued": True})

    result = scheduler_jobs.job_postmarket_risk_model({"max_units": 1})

    assert result == {"queued": True}
    assert captured["task_type"] == "risk_model.daily_backfill"
    # 单日：start=end=target；max_units 默认 1
    assert captured["payload"] == {"start_date": "2026-06-26", "end_date": "2026-06-26", "max_units": 1}
    assert captured["idempotency_key"] == "scheduler:postmarket_risk_model:2026-06-26"
    assert captured["max_retries"] == 1
    assert captured["timeout_seconds"] == 900  # 默认 900s（据 RM 单日计时收紧）


def test_job_skips_when_gate_not_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    not_ready = {"skipped": True, "should_queue": False, "reason": "required_market_data_lag", "stale_datasets": ["daily_basic"]}
    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", lambda args, *, required_datasets=None: not_ready)
    monkeypatch.setattr(scheduler_jobs, "_enqueue_scheduler_task", lambda **kwargs: pytest.fail("must not enqueue when gate not ready"))

    result = scheduler_jobs.job_postmarket_risk_model({})

    assert result is not_ready


def test_job_gate_requires_synced_datasets_not_daily_returns(monkeypatch: pytest.MonkeyPatch) -> None:
    # 命门：RM 不依赖 daily_returns → gate 只需 synced datasets（全 gate 可见），不含 daily_returns
    seen: dict = {}

    def fake_gate(args, *, required_datasets=None):
        seen["required_datasets"] = required_datasets
        return {"should_queue": False, "reason": "before_ready_window"}

    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", fake_gate)
    scheduler_jobs.job_postmarket_risk_model({})

    assert seen["required_datasets"] == ["daily", "daily_basic", "adj_factors"]
    assert "daily_returns" not in seen["required_datasets"]


def test_job_honors_custom_timeout_and_max_units(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    monkeypatch.setattr(scheduler_jobs, "_postmarket_followup_gate", lambda args, *, required_datasets=None: _ready_gate())
    monkeypatch.setattr(scheduler_jobs, "_enqueue_scheduler_task", lambda **kwargs: captured.update(kwargs) or {"queued": True})

    scheduler_jobs.job_postmarket_risk_model({"max_units": 3, "timeout_seconds": 7200})

    assert captured["payload"]["max_units"] == 3
    assert captured["timeout_seconds"] == 7200


def test_register_default_jobs_registers_postmarket_risk_model(monkeypatch: pytest.MonkeyPatch) -> None:
    registered: list = []
    monkeypatch.setattr(scheduler_jobs, "register_job", lambda job: registered.append(job))

    names = scheduler_jobs.register_default_jobs()

    assert "postmarket_risk_model" in names
    job = next(j for j in registered if j.name == "postmarket_risk_model")
    assert job.handler is scheduler_jobs.job_postmarket_risk_model
    assert (job.cron_hour, job.cron_minute) == (22, 30)  # 错峰 pipeline 21:00
    assert job.cron_weekdays == (0, 1, 2, 3, 4) and job.skip_holidays is True
    assert job.args.get("max_units") == 1 and job.args.get("timeout_seconds") == 900
