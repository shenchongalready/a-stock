from __future__ import annotations

from datetime import date

import pytest

from src.services.data_sync import data_history_service
from src.services.data_sync.task_handlers import known_task_types


def test_data_history_task_retired() -> None:
    # 死码删车(2026-07-10):判死·防复活哨兵(逃生门=直调 run_data_history_backfill·C 型)
    assert "data_history.daily_backfill" not in set(known_task_types())


def test_data_history_missing_trade_dates_uses_open_days(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_sync_trade_calendar(start_date: date, end_date: date, exchange: str = "SSE") -> dict:
        return {"start_date": start_date, "end_date": end_date, "exchange": exchange}

    def fake_fetch_all(sql: str, params: dict):
        if "FROM trade_calendar" in sql:
            return [
                {"cal_date": date(2026, 6, 12)},
                {"cal_date": date(2026, 6, 15)},
                {"cal_date": date(2026, 6, 16)},
            ]
        if "FROM ts_daily_quotes" in sql:
            return [{"trade_date": date(2026, 6, 12)}]
        raise AssertionError(sql)

    monkeypatch.setattr(data_history_service, "sync_trade_calendar", fake_sync_trade_calendar)
    monkeypatch.setattr(data_history_service, "fetch_all", fake_fetch_all)

    assert data_history_service.missing_trade_dates(
        dataset="daily",
        start_date=date(2026, 6, 12),
        end_date=date(2026, 6, 16),
    ) == [date(2026, 6, 15), date(2026, 6, 16)]


def test_data_history_rejects_unsupported_dataset() -> None:
    with pytest.raises(ValueError, match="unsupported data history dataset"):
        data_history_service.missing_trade_dates(
            dataset="fund_daily",
            start_date=date(2026, 6, 12),
            end_date=date(2026, 6, 16),
        )
