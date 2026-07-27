"""validation_rows daily_basic 同款消热点 差分台.

The daily_basic variant (pe_ttm/pb/ps_ttm/turnover_rate/volume_ratio factors) now reads
factor_value straight off daily_returns.<column> (same-day, carried in at refresh) and computes
fwd_return = EXP(Σ ret over the leading :horizon trading days) − 1 — no ts_daily_basic /
ts_daily_quotes / q0/qf LATERAL. SQL byte-equivalence / latency is the Codex gate; these cover:
- SQL shape: factor off daily_returns, fwd_return window, MATERIALIZED, no hypertable join.
- fwd_return: EXP(Σ ret) − 1 == adj_close ratio − 1 within 1e-9.
- factor_value same-day materialized equivalence: the refresh carries same-day b.<col> into daily_returns.
"""
from __future__ import annotations

import math
from datetime import date

import pytest

from src.repositories import timescale_historical_validation_mixin as vm
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.data_sync import daily_returns_service as drs

pytestmark = pytest.mark.unit

_BASIC_COLUMNS = ("pe_ttm", "pb", "ps_ttm", "volume_ratio")  # turnover_rate already in daily_returns


def _fake_session_scope(captured):
    class _Result:
        def mappings(self):
            return self

        def all(self):
            return []

    class _Session:
        def execute(self, clause, params=None):
            captured.append((str(clause), params))
            return _Result()

    class _Scope:
        def __enter__(self):
            return _Session()

        def __exit__(self, *a):
            return False

    return lambda: _Scope()


def test_daily_basic_reads_factor_off_daily_returns_no_hypertable(monkeypatch):
    captured: list = []
    monkeypatch.setattr(vm, "fetch_val", lambda *a, **k: date(2026, 6, 18))
    monkeypatch.setattr(vm, "session_scope", _fake_session_scope(captured))

    store = TimescaleHistoricalStore()
    monkeypatch.setattr(store, "latest_synced_market_date", lambda: date(2026, 6, 18))  # window-start 走真库,哨兵下须 mock
    store.validation_rows(source="daily_basic", column="pe_ttm", horizon_days=5,
                          window_days=365, sample_limit=1000)

    main_sql, params = captured[-1]
    assert "d.pe_ttm AS factor_value" in main_sql  # factor straight off daily_returns
    assert "EXP(SUM(d.ret) OVER w_future) - 1 AS fwd_return" in main_sql
    assert "ROWS BETWEEN 1 FOLLOWING AND :horizon FOLLOWING" in main_sql
    assert "rw.future_count = :horizon" in main_sql      # full horizon window (old qf INNER JOIN)
    assert "rw.factor_value IS NOT NULL" in main_sql      # old candidates WHERE <column> IS NOT NULL
    assert "candidates AS MATERIALIZED" in main_sql
    assert "FROM daily_returns d" in main_sql
    assert "ts_daily_basic" not in main_sql and "ts_daily_quotes" not in main_sql  # no hypertable join
    assert "q0.adj_close" not in main_sql and "qf.adj_close" not in main_sql       # q0/qf LATERAL gone
    assert params["horizon"] == 5


def test_daily_basic_column_whitelisted(monkeypatch):
    monkeypatch.setattr(vm, "fetch_val", lambda *a, **k: date(2026, 6, 18))
    monkeypatch.setattr(vm, "session_scope", _fake_session_scope([]))
    store = TimescaleHistoricalStore()
    monkeypatch.setattr(store, "latest_synced_market_date", lambda: date(2026, 6, 18))  # window-start 先于列白名单校验,须 mock
    with pytest.raises(ValueError):  # not in allowed_columns → no f-string injection
        store.validation_rows(source="daily_basic", column="ts_code); DROP TABLE x; --",
                              horizon_days=5, window_days=365, sample_limit=1000)


def test_fwd_return_window_equals_price_ratio_within_1e9():
    adj = [10.0, 10.5, 10.2, 11.0, 11.3, 11.1, 11.6, 12.0]
    ret = [None] + [math.log(adj[i] / adj[i - 1]) for i in range(1, len(adj))]
    horizon = 3
    for t in range(0, len(adj) - horizon):
        future = ret[t + 1 : t + horizon + 1]  # exactly `horizon` terms
        assert len(future) == horizon
        fr_window = math.exp(sum(future)) - 1
        fr_direct = adj[t + horizon] / adj[t] - 1
        assert abs(fr_window - fr_direct) <= 1e-9


def test_factor_value_same_day_materialized_from_basic():
    # factor_value passthrough: the refresh carries SAME-DAY b.<col> into daily_returns.<col>
    # (no as-of drift) → validation reading d.<col> == the old ts_daily_basic same-day read.
    refresh = drs._REFRESH_DAILY_RETURNS
    for col in _BASIC_COLUMNS:
        assert f"b.{col}::double precision AS {col}" in refresh  # same-day from ts_daily_basic b
    insert_line = refresh.split("WITH")[0]
    for col in _BASIC_COLUMNS:
        assert col in insert_line  # carried into the daily_returns INSERT column list
