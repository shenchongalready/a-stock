from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from src.repositories import timescale_historical_validation_mixin as validation_mixin
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.factor import factor_zoo_market, factor_zoo_service
from src.services.stock import quant_backtest_market


pytestmark = pytest.mark.unit

_V2 = factor_zoo_service.FACTOR_ZOO_QUERY_VERSION


def _flat(sql: str) -> str:
    return " ".join(sql.split())


def test_timeseries_join_sources_are_explicitly_window_bounded(monkeypatch):
    captured: dict[str, str] = {}

    def factor_fetch(sql, _params):
        captured["factor"] = _flat(str(sql))
        return []

    def quant_fetch(sql, _params):
        captured["quant"] = _flat(str(sql))
        return []

    monkeypatch.setattr(factor_zoo_market, "fetch_all", factor_fetch)
    monkeypatch.setattr(quant_backtest_market, "fetch_all", quant_fetch)
    factor_zoo_market.load_qfq_market_rows(
        ts_codes=["000001.SZ"],
        start_date=date(2026, 1, 10),
        end_date=date(2026, 1, 30),
        lookback_days=30,
        max_symbols=1,
    )
    quant_backtest_market.load_quant_backtest_rows(
        ts_codes=["000001.SZ"],
        start_date=date(2026, 1, 10),
        end_date=date(2026, 1, 30),
        lookback_days=30,
        max_symbols=1,
    )

    bounded = "WHERE trade_date BETWEEN :lookback_start AND :end_date"
    assert f"FROM ts_adj_factors {bounded}" in captured["factor"]
    assert f"FROM ts_daily_basic {bounded}" in captured["factor"]
    assert f"FROM ts_adj_factors {bounded}" in captured["quant"]
    assert f"FROM ts_daily_limits {bounded}" in captured["quant"]


class _Result:
    def __init__(self, *, rows: list[dict[str, Any]] | None = None, scalar: Any = None):
        self._rows = rows or []
        self._scalar = scalar

    def scalar_one_or_none(self):
        return self._scalar

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _VersionSession:
    def __init__(self, mixed_rows: list[dict[str, Any]] | None = None):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.mixed_rows = mixed_rows or []

    def execute(self, statement, params=None):
        sql = str(statement)
        values = dict(params or {})
        self.calls.append((sql, values))
        if "to_regclass" in sql:
            return _Result(scalar="factor_validation_daily_stats")
        if "SELECT factor, window_days" in sql:
            return _Result(rows=self.mixed_rows)
        return _Result()


def _scope(session: _VersionSession):
    @contextmanager
    def context():
        yield session

    return context


def test_validation_stats_upsert_explicitly_persists_v2(monkeypatch):
    session = _VersionSession()
    monkeypatch.setattr(validation_mixin, "session_scope", _scope(session))
    written = TimescaleHistoricalStore().upsert_factor_validation_daily_stats(
        factor="academic_carhart_mom",
        horizon_days=20,
        window_days=365,
        quantiles=5,
        min_samples_per_date=20,
        data_latest_date=date(2026, 1, 30),
        rows=[{"trade_date": date(2026, 1, 10), "samples": 500, "rank_ic": 0.08}],
        query_version=_V2,
    )

    insert_sql, insert_params = session.calls[-1]
    assert written == 1
    assert insert_params["query_version"] == "alpha_zoo_v2_unitfix"
    assert "data_latest_date, query_version, trade_date" in _flat(insert_sql)
    assert "query_version = EXCLUDED.query_version" in insert_sql


def test_validation_stats_batch_surfaces_stored_versions_without_filter(monkeypatch):
    mixed = [
        {"factor": "academic_hml", "trade_date": date(2026, 1, 9), "rank_ic": -0.9, "query_version": "v1"},
        {"factor": "academic_carhart_mom", "trade_date": date(2026, 1, 10), "rank_ic": 0.08, "query_version": _V2},
    ]
    session = _VersionSession(mixed)
    monkeypatch.setattr(validation_mixin, "session_scope", _scope(session))
    rows = TimescaleHistoricalStore().list_factor_validation_daily_stats_batch(
        factors=["academic_hml", "academic_carhart_mom"],
        horizon_days=20,
        windows=[365],
        quantiles=5,
        min_samples_per_date=20,
        data_latest_date=date(2026, 1, 30),
    )

    select_sql, select_params = session.calls[-1]
    assert [row["query_version"] for row in rows] == ["v1", _V2]
    assert "query_version = :query_version" not in select_sql
    assert "query_version" not in select_params


def test_factor_zoo_bench_threads_v2_into_validation_writer(monkeypatch):
    definition = SimpleNamespace(
        id="academic_carhart_mom",
        zoo="academic",
        formula="momentum",
        guard_status="pass",
        license="Apache-2.0",
        citation="test",
        min_warmup_bars=2,
    )
    dates = [date(2026, 1, 1), date(2026, 1, 2)]
    codes = ["000001.SZ", "000002.SZ"]
    rows = [
        {"ts_code": code, "trade_date": trade_date, "close": 10.0 + index}
        for index, trade_date in enumerate(dates)
        for code in codes
    ]
    captured: dict[str, Any] = {}

    class _Analytics:
        def upsert_factor_snapshots(self, snapshot_rows, *, ingest_batch_id=None):
            return len(snapshot_rows)

    class _Historical:
        def upsert_factor_validation_daily_stats(self, **kwargs):
            captured.update(kwargs)
            return len(kwargs["rows"])

    monkeypatch.setattr(factor_zoo_service, "get_factor", lambda _factor_id: definition)
    monkeypatch.setattr(factor_zoo_service, "load_market_rows", lambda **_kwargs: rows)
    monkeypatch.setattr(
        factor_zoo_service,
        "evaluate_factor",
        lambda _definition, _panel: pd.DataFrame([[1.0, 2.0], [1.5, 2.5]], index=dates, columns=codes),
    )
    monkeypatch.setattr(
        factor_zoo_service,
        "_validation_stats",
        lambda **_kwargs: [{"trade_date": dates[0], "samples": 2, "rank_ic": 0.1, "spread": 0.02}],
    )
    monkeypatch.setattr(factor_zoo_service, "_ANALYTICS_STORE", _Analytics())
    monkeypatch.setattr(factor_zoo_service, "_HISTORICAL_STORE", _Historical())

    result = factor_zoo_service.run_factor_bench(
        {
            "factor_ids": ["academic_carhart_mom"],
            "ts_codes": codes,
            "start_date": dates[0].isoformat(),
            "end_date": dates[-1].isoformat(),
            "horizon_days": 1,
            "window_days": 60,
            "quantiles": 2,
            "min_samples_per_date": 2,
            "max_symbols": 2,
        }
    )

    assert result["ok"] is True
    assert captured["query_version"] == _V2
