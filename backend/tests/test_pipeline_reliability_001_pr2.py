from __future__ import annotations

from datetime import datetime

from src.services.data_sync.scheduler_service import JobDefinition, _is_due, _next_run_at


def _noop(_args: dict) -> dict:
    return {}


def test_cron_job_missed_exact_minute_runs_once_later_same_day() -> None:
    job = JobDefinition(
        name="postmarket_quote_sync",
        handler=_noop,
        cron_hour=20,
        cron_minute=0,
        cron_weekdays=(2,),
    )
    now = datetime(2026, 6, 17, 20, 6, 12)

    assert _is_due(job, now) is True
    assert _next_run_at(job, now) == datetime(2026, 6, 17, 20, 0)

    job.last_scheduled_slot = datetime(2026, 6, 17, 20, 0)

    assert _is_due(job, now) is False


def test_cron_job_uses_latest_cross_date_slot_for_grace_decision() -> None:
    grace_seconds = 6 * 60 * 60
    job = JobDefinition(
        name="postmarket_quote_sync",
        handler=_noop,
        cron_hour=20,
        cron_minute=0,
        misfire_grace_seconds=grace_seconds,
    )
    before_today_slot = datetime(2026, 6, 17, 19, 59, 59)
    previous_slot = datetime(2026, 6, 16, 20, 0)

    assert _is_due(job, before_today_slot) is True
    assert _next_run_at(job, before_today_slot) == previous_slot
    assert (before_today_slot - previous_slot).total_seconds() > grace_seconds

    # Once the over-grace slot is claimed and recorded SKIPPED, the watermark
    # prevents it from being retried while waiting for today's legal minute.
    job.last_scheduled_slot = previous_slot
    assert _is_due(job, before_today_slot) is False

    after_midnight = datetime(2026, 6, 18, 0, 6)
    latest_slot = datetime(2026, 6, 17, 20, 0)
    assert _is_due(job, after_midnight) is True
    assert _next_run_at(job, after_midnight) == latest_slot
    assert (after_midnight - latest_slot).total_seconds() <= grace_seconds


def test_hourly_cron_minute_misfire_runs_once_for_latest_hour_slot() -> None:
    job = JobDefinition(name="provider_health_snapshot", handler=_noop, cron_minute=30)
    now = datetime(2026, 6, 17, 11, 35, 0)

    assert _is_due(job, now) is True
    assert _next_run_at(job, now) == datetime(2026, 6, 17, 11, 30)

    job.last_scheduled_slot = datetime(2026, 6, 17, 11, 30)

    assert _is_due(job, datetime(2026, 6, 17, 11, 40, 0)) is False
    assert _is_due(job, datetime(2026, 6, 17, 12, 31, 0)) is True
