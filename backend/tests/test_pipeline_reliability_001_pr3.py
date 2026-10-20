from __future__ import annotations

from datetime import date, datetime

from src.services.data_sync import data_incremental_schedule_service as schedule


def test_postmarket_incremental_decision_catches_multi_day_trade_gap(monkeypatch) -> None:
    monkeypatch.setattr(schedule, "_latest_closed_trade_date", lambda today, exchange="SSE", lag_days=1: date(2026, 6, 16))
    monkeypatch.setattr(schedule, "_open_trade_dates", lambda start, end, exchange="SSE": [date(2026, 6, 15), date(2026, 6, 16)])
    monkeypatch.setattr(
        schedule,
        "latest_dataset_dates",
        lambda datasets: {
            key: {
                "daily": date(2026, 6, 12),
                "daily_basic": date(2026, 6, 16),
                "fund_daily": date(2026, 6, 13),
            }.get(key)
            for key in datasets
        },
    )

    decision = schedule.build_postmarket_incremental_decision(now=datetime(2026, 6, 17, 20, 6), days_back=2)

    assert decision["should_queue"] is True
    assert decision["target_trade_date"] == "2026-06-16"
    assert decision["missing_datasets"] == ["daily", "fund_daily"]
    assert decision["missing_trade_dates"] == ["2026-06-15", "2026-06-16"]
    assert decision["payload"]["end_date"] == "2026-06-16"
    assert decision["payload"]["days_back"] == 5


def test_postmarket_followup_uses_latest_closed_trade_date(monkeypatch) -> None:
    monkeypatch.setattr(schedule, "_latest_closed_trade_date", lambda today, exchange="SSE", lag_days=1: date(2026, 6, 16))
    monkeypatch.setattr(
        schedule,
        "latest_dataset_dates",
        lambda datasets: {key: {"daily": date(2026, 6, 16), "adj_factors": date(2026, 6, 16)}.get(key) for key in datasets},
    )

    decision = schedule.build_postmarket_followup_decision(
        now=datetime(2026, 6, 17, 20, 6),
        required_datasets=["daily", "adj_factors"],
    )

    assert decision["should_queue"] is True
    assert decision["target_trade_date"] == "2026-06-16"
    assert decision["idempotency_suffix"] == "2026-06-16"


def test_postmarket_enrichment_targets_actual_core_complete_latest(monkeypatch) -> None:
    monkeypatch.setattr(schedule, "_open_trade_dates", lambda start, end, exchange="SSE": [date(2026, 6, 15), date(2026, 6, 16)])
    monkeypatch.setattr(
        schedule,
        "latest_dataset_dates",
        lambda datasets: {
            key: {
                "daily": date(2026, 6, 16),
                "daily_basic": date(2026, 6, 16),
                "adj_factors": date(2026, 6, 12),
                "stock_fund_flow_daily": date(2026, 6, 13),
            }.get(key)
            for key in datasets
        },
    )

    decision = schedule.build_postmarket_enrichment_decision(now=datetime(2026, 6, 17, 13, 0), days_back_limit=2)

    assert decision["should_queue"] is True
    assert decision["target_trade_date"] == "2026-06-16"
    assert decision["payload"]["end_date"] == "2026-06-16"
    assert decision["payload"]["days_back"] == 5
    assert decision["missing_trade_dates"] == ["2026-06-15", "2026-06-16"]
