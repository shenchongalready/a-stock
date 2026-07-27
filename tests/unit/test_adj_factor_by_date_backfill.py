from __future__ import annotations

from datetime import date

import pytest

from src.services.data_sync import data_backfill_execution_service as backfill_service


pytestmark = pytest.mark.unit


class _AdjClient:
    calls: list[date] = []

    def adj_factor_by_date(self, trade_date: date) -> list[dict]:
        self.calls.append(trade_date)
        return [
            {"ts_code": "000001.SZ", "trade_date": trade_date.isoformat(), "adj_factor": "1.1"},
            {"ts_code": "000002.SZ", "trade_date": trade_date.isoformat(), "adj_factor": "1.2"},
        ]


class _TimescaleStore:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def upsert_adj_factors(self, rows: list[dict], *, ingest_batch_id: str) -> int:
        assert ingest_batch_id.startswith("adj_factor_backfill_by_date:")
        self.rows.extend(rows)
        return len(rows)


def test_adj_factor_universe_backfill_uses_by_date_path(monkeypatch) -> None:
    store = _TimescaleStore()
    _AdjClient.calls = []
    monkeypatch.setattr(backfill_service.config_service, "is_system_tushare_configured", lambda: True)
    monkeypatch.setattr(backfill_service.config_service, "get_system_tushare_parallel_workers", lambda workers=None: 1)
    monkeypatch.setattr(
        backfill_service,
        "_open_trade_dates_for_adj_backfill",
        lambda start, end: [date(2026, 6, 15), date(2026, 6, 16)],
    )
    monkeypatch.setattr(backfill_service.config_service, "make_system_tushare_client", lambda *a, **k: _AdjClient())
    monkeypatch.setattr(backfill_service, "_TIMESCALE_STORE", store)

    result = backfill_service.backfill_adj_factors_for_universe(
        start_date=date(2026, 6, 15),
        end_date=date(2026, 6, 16),
        ts_codes=["000001.SZ"],
        workers=1,
    )

    assert _AdjClient.calls == [date(2026, 6, 15), date(2026, 6, 16)]
    assert result["sync_mode"] == "by_trade_date"
    assert result["trade_date_count"] == 2
    assert result["requested_ts_code_filter_ignored"] is True
    assert result["total_synced"] == 4
    assert result["total_timescale_synced"] == 4
    assert {row["ts_code"] for row in store.rows} == {"000001.SZ", "000002.SZ"}
