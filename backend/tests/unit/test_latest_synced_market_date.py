"""假新鲜修 — latest_synced_market_date + migration of the 12 latest_market_quote_date callers.

latest_market_quote_date() = MAX(ts_daily_quotes) was propped false-fresh by a single on-demand
stock row. The full-market criterion reads data_sync_progress (dataset='daily', status='OK'). All
12 callers + breadth's _latest_trade_date migrate; the cache-key group (validate_factor write,
factor_history write, list_factor_validation_daily_stats reads) must stay same-source or the
data_latest_date cache key mismatches → permanent miss.
"""
from __future__ import annotations

from datetime import date

import pytest

from src.repositories import timescale_historical_market_mixin as mm
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.market import market_breadth_service as mbs

pytestmark = pytest.mark.unit

_SYNCED_FRAGMENT = "data_sync_progress WHERE dataset = 'daily' AND status = 'OK'"


def test_latest_synced_market_date_sql_and_none(monkeypatch):
    captured: dict = {}

    def fake_fetch_val(sql, *a, **k):
        captured["sql"] = sql
        return date(2026, 6, 18)

    monkeypatch.setattr(mm, "fetch_val", fake_fetch_val)
    store = TimescaleHistoricalStore()
    assert store.latest_synced_market_date() == date(2026, 6, 18)
    sql = captured["sql"]
    assert "MAX(trade_date)" in sql and _SYNCED_FRAGMENT in sql
    assert "ts_daily_quotes" not in sql  # criterion (a) only — NOT a MAX-any source

    # no OK day → None (deliberately NOT a MAX-any fallback)
    monkeypatch.setattr(mm, "fetch_val", lambda sql, *a, **k: None)
    assert store.latest_synced_market_date() is None


def test_breadth_latest_uses_synced_criterion(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(mbs, "fetch_val", lambda sql, *a, **k: captured.update(sql=sql) or date(2026, 6, 18))
    monkeypatch.setattr(mbs, "fetch_one", lambda sql, params: {"total": 1, "limit_rows": 1})
    mbs.compute_market_breadth()  # default date → _latest_trade_date()
    assert _SYNCED_FRAGMENT in captured["sql"]
    assert "ts_daily_quotes" not in captured["sql"]  # no longer MAX(ts_daily_quotes)


def _src(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


_MIGRATED_FILES = (
    "src/repositories/timescale_historical_market_mixin.py",
    "src/repositories/timescale_historical_validation_mixin.py",
    "src/services/factor/factor_history_summary_service.py",
    "src/services/factor/factor_parts/validation.py",
    "src/services/research_portfolio/backtest.py",
    "src/services/market/market_regime_service.py",
    "src/services/market/market_breadth_service.py",
)


def test_migration_complete_no_stale_max_any_callers():
    # the def is "def latest_market_quote_date(self)" — the CALL form "latest_market_quote_date()"
    # must be gone everywhere (every caller moved to the synced criterion)
    for path in _MIGRATED_FILES:
        assert "latest_market_quote_date()" not in _src(path), f"stale MAX-any caller in {path}"


def test_cache_group_write_read_same_source():
    # factor_validation_daily_stats is keyed by data_latest_date; write + read must use the SAME
    # criterion (else the key mismatches → permanent miss). All three sit on latest_synced now.
    write_validate = _src("src/services/factor/factor_parts/validation.py")
    write_history = _src("src/services/factor/factor_history_summary_service.py")
    read_lists = _src("src/repositories/timescale_historical_validation_mixin.py")
    for src in (write_validate, read_lists):
        assert "latest_synced_market_date()" in src
        assert "latest_market_quote_date()" not in src
    assert "upsert_factor_validation_daily_stats" not in write_history
    assert "latest_synced_market_date()" not in write_history
