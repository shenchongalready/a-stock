"""validation_rows daily_quotes 修向 A 差分台 — daily_returns window replaces qp/qf LATERAL.

SQL byte-equivalence / real latency is the Codex gate. These cover (sandbox):
- 数学等价 + 容差: EXP(Σ ret) − 1 == adj_close ratio − 1, within 1e-9 (telescoping log returns).
- off-by-one: the past window spans exactly :lookback trading days, the future window :horizon.
- COUNT(ret) guard: a window with < L/H rows or a NULL ret (first day) is dropped, no silent
  undercount (SUM ignores NULL → the count filter catches it).
- SQL shape: returns_window CTE + EXP(SUM(ret) OVER ...) + the count filters; qp/qf gone.
- un-swallow (folded from ca15b3d): _validation_rows propagates a store error + threads the timeout.
"""
from __future__ import annotations

import math
from datetime import date

import pytest
from sqlalchemy.exc import SQLAlchemyError

from src.repositories import timescale_historical_validation_mixin as vm
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.factor.factor_parts import validation as val

pytestmark = pytest.mark.unit


def test_window_return_equals_price_ratio_within_1e9():
    # adj_close series for one stock; ret[i] = LN(adj[i]/adj[i-1]) (daily_returns.ret, full precision)
    adj = [10.0, 10.5, 10.2, 11.0, 11.3, 11.1, 11.6, 12.0, 11.8, 12.4, 12.1]
    ret = [None] + [math.log(adj[i] / adj[i - 1]) for i in range(1, len(adj))]
    lookback, horizon = 5, 3
    for t in range(lookback, len(adj) - horizon):
        # factor_value: EXP(Σ ret[t-lookback+1 .. t]) − 1  ==  adj[t]/adj[t-lookback] − 1
        past = ret[t - lookback + 1 : t + 1]  # exactly `lookback` terms (off-by-one check)
        assert len(past) == lookback
        fv_window = math.exp(sum(past)) - 1
        fv_direct = adj[t] / adj[t - lookback] - 1
        assert abs(fv_window - fv_direct) <= 1e-9
        # fwd_return: EXP(Σ ret[t+1 .. t+horizon]) − 1  ==  adj[t+horizon]/adj[t] − 1
        future = ret[t + 1 : t + horizon + 1]  # exactly `horizon` terms
        assert len(future) == horizon
        fr_window = math.exp(sum(future)) - 1
        fr_direct = adj[t + horizon] / adj[t] - 1
        assert abs(fr_window - fr_direct) <= 1e-9


def test_count_filter_guards_incomplete_and_null_windows():
    lookback = 5
    # SQL: COUNT(ret) OVER w_past must == :lookback. SUM ignores NULL → a window with a NULL ret
    # would undercount; the count filter drops it so the wrong value is never returned.
    full = [0.10, 0.20, 0.10, 0.00, 0.05]
    has_null = [0.10, 0.20, None, 0.10, 0.05]  # a stock's first-ever day → ret NULL inside the window
    too_few = [0.10, 0.20, 0.10]  # stock early in history, < lookback prior rows
    assert sum(1 for r in full if r is not None) == lookback  # kept
    assert sum(1 for r in has_null if r is not None) != lookback  # dropped (no silent undercount)
    assert sum(1 for r in too_few if r is not None) != lookback  # dropped (INNER 剔除)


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


def test_validation_rows_daily_quotes_window_sql_and_offsets(monkeypatch):
    captured: list = []
    monkeypatch.setattr(vm, "fetch_val", lambda *a, **k: date(2026, 6, 18))  # latest_synced + window start
    monkeypatch.setattr(vm, "session_scope", _fake_session_scope(captured))

    store = TimescaleHistoricalStore()
    # window-start 走 _analysis_window_start → latest_synced_market_date(market mixin 的 fetch_val,
    # 非上面 mock 的 vm.fetch_val)→ 哨兵要求 mock 真库;固定日期即可(SQL 形态/params 与日期无关)。
    monkeypatch.setattr(store, "latest_synced_market_date", lambda: date(2026, 6, 18))
    store.validation_rows(
        source="daily_quotes", lookback=20, horizon_days=5,
        window_days=365, sample_limit=1000, statement_timeout="300s",
    )

    main_sql, main_params = captured[-1]  # the SELECT (after SET jit + set_config timeout)
    assert "WITH returns_window AS" in main_sql
    assert "EXP(SUM(d.ret) OVER w_past) - 1 AS factor_value" in main_sql
    assert "EXP(SUM(d.ret) OVER w_future) - 1 AS fwd_return" in main_sql
    assert "ROWS BETWEEN :lookback_preceding PRECEDING AND CURRENT ROW" in main_sql
    assert "ROWS BETWEEN 1 FOLLOWING AND :horizon FOLLOWING" in main_sql
    assert "rw.past_count = :lookback" in main_sql and "rw.future_count = :horizon" in main_sql
    assert "FROM daily_returns d" in main_sql
    assert "qp.adj_close" not in main_sql and "qf.adj_close" not in main_sql  # qp/qf LATERAL gone
    # candidates MATERIALIZED (optimization fence) + filter/LIMIT before the market-cap join
    assert "candidates AS MATERIALIZED" in main_sql
    # total_mv now carried in daily_returns (same-day, at refresh) → read off the window/candidates;
    # NO ts_daily_basic join at all (no chunk fan-out / full-table hash / per-row LATERAL)
    assert "d.total_mv" in main_sql and "c.total_mv" in main_sql
    assert "ts_daily_basic" not in main_sql
    # off-by-one: lookback window = (lookback-1) preceding + current = lookback terms
    assert main_params["lookback_preceding"] == 19
    assert main_params["lookback"] == 20 and main_params["horizon"] == 5
    # parametrized timeout threaded to set_config (not a hardcoded '20s')
    timeout_params = [p for _s, p in captured if p and "statement_timeout" in p]
    assert timeout_params and timeout_params[0]["statement_timeout"] == "300s"


def test_validation_rows_un_swallow_propagates(monkeypatch):
    captured: dict = {}

    class _RaisingStore:
        def validation_rows(self, *, statement_timeout, **_kw):
            captured["statement_timeout"] = statement_timeout
            raise SQLAlchemyError("canceling statement due to statement timeout")

    monkeypatch.setattr(val, "_TIMESCALE_STORE", _RaisingStore())
    # old code swallowed this to [] (silent refresh failure); now it propagates (DE-FABRICATION)
    with pytest.raises(SQLAlchemyError):
        val._validation_rows("momentum_20d", 5, 365, 1000, statement_timeout="300s")
    assert captured["statement_timeout"] == "300s"  # timeout threaded source → store
