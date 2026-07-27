"""B-P1-5 latest-row queries avoid Timescale SkipScan without changing PIT semantics."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest

from src.repositories import pit_data_repository
from src.repositories import timescale_historical_market_mixin as market_mixin
from src.repositories import timescale_historical_validation_mixin as validation_mixin
from src.repositories.risk_model_repository_parts import factor_returns
from src.services.account import account_rebalance_service
from src.services.factor.factor_parts import context_batch

pytestmark = pytest.mark.unit


class _RowsResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> "_RowsResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _CaptureSession:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.sql = ""
        self.params: dict[str, Any] = {}

    def execute(self, sql: Any, params: dict[str, Any]) -> _RowsResult:
        self.sql = str(sql)
        self.params = params
        return _RowsResult(self.rows)


def _scope(session: _CaptureSession):
    @contextmanager
    def _cm():
        yield session

    return _cm


def test_latest_daily_quotes_use_per_code_lateral_and_keep_stopped_stock(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    stopped = {"ts_code": "000002.SZ", "trade_date": date(2026, 7, 10), "close": 9.8}

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update(sql=sql, params=params)
        return [stopped]

    monkeypatch.setattr(market_mixin, "fetch_all", fake_fetch_all)
    result = market_mixin.TimescaleHistoricalMarketMixin().latest_daily_quote_by_codes(
        ts_codes=["000002.sz", "000002.SZ", "600519.sh"]
    )

    assert result == {"000002.SZ": stopped}  # 每 code 独立回溯，停牌日旧于别票也保留
    assert captured["params"]["codes"] == ["000002.SZ", "600519.SH"]
    assert "unnest(CAST(:codes AS text[]))" in captured["sql"]
    assert "JOIN LATERAL" in captured["sql"] and "LIMIT 1" in captured["sql"]
    assert "DISTINCT ON" not in captured["sql"] and "trade_date >=" not in captured["sql"]


def test_latest_daily_basic_uses_lateral_then_preserves_market_cap_order(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"ts_code": "600519.SH", "total_mv": 2.0}, {"ts_code": "000001.SZ", "total_mv": 1.0}]
    session = _CaptureSession(rows)
    monkeypatch.setattr(validation_mixin, "session_scope", _scope(session))

    result = validation_mixin.TimescaleHistoricalValidationMixin().latest_daily_basic_for_codes(
        ts_codes=["600519.sh", "000001.sz", "600519.SH"], limit=2
    )

    assert result == rows
    assert session.params == {"ts_codes": ["000001.SZ", "600519.SH"], "limit": 2}
    assert "JOIN LATERAL" in session.sql and "LIMIT 1" in session.sql
    assert "ORDER BY b.total_mv DESC NULLS LAST" in session.sql
    assert "DISTINCT ON" not in session.sql


def test_composite_alpha_uses_per_code_lateral_with_source_and_pit_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update(sql=sql, params=params)
        return [{"ts_code": "000001.SZ", "score": 0.42}]

    monkeypatch.setattr(account_rebalance_service, "fetch_all", fake_fetch_all)
    result = account_rebalance_service._composite_alpha(
        ["000001.sz", "000001.SZ"], date(2026, 7, 15)
    )

    assert result == {"000001.SZ": 0.42}
    assert captured["params"]["codes"] == ["000001.SZ"]
    assert "JOIN LATERAL" in captured["sql"] and "LIMIT 1" in captured["sql"]
    assert "snapshot.factor_date <= :d" in captured["sql"]
    assert "snapshot.source = 'factor_service'" in captured["sql"]
    assert "DISTINCT ON" not in captured["sql"]


def test_pit_industries_use_lateral_and_keep_interval_predicates(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    row = {
        "ts_code": "000001.SZ",
        "industry_code": "801010.SI",
        "industry_name": "农林牧渔",
        "in_date": date(2020, 1, 1),
    }

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update(sql=sql, params=params)
        return [row]

    monkeypatch.setattr(pit_data_repository, "fetch_all", fake_fetch_all)
    result = pit_data_repository.industries_as_of(["000001.sz"], "2026-07-15", level=1)

    assert result == {"000001.SZ": row}
    assert "JOIN LATERAL" in captured["sql"] and "LIMIT 1" in captured["sql"]
    assert "m.in_date <= :as_of" in captured["sql"]
    assert "m.out_date IS NULL OR :as_of < m.out_date" in captured["sql"]
    assert "ORDER BY m.in_date DESC, m.industry_code" in captured["sql"]
    assert "DISTINCT ON" not in captured["sql"]


@pytest.mark.parametrize(
    ("loader", "table", "limit"),
    [
        (context_batch._batch_daily_quotes, "ts_daily_quotes", 260),
        (context_batch._batch_daily_basic, "ts_daily_basic", 1),
        (context_batch._batch_adj_factors, "ts_adj_factors", 260),
    ],
)
def test_context_market_batches_use_per_code_lateral(
    monkeypatch: pytest.MonkeyPatch,
    loader: Any,
    table: str,
    limit: int,
) -> None:
    captured: dict[str, Any] = {}

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        captured.update(sql=sql, params=params)
        return [{"ts_code": "000001.SZ", "trade_date": date(2026, 7, 15)}]

    monkeypatch.setattr(context_batch, "fetch_all", fake_fetch_all)
    result = loader(["000001.SZ"])

    assert list(result) == ["000001.SZ"]
    assert table in captured["sql"]
    assert "unnest(CAST(:codes AS text[]))" in captured["sql"] and "JOIN LATERAL" in captured["sql"]
    assert "ROW_NUMBER() OVER" not in captured["sql"]
    # DP-P0-1 ②:有界 LATERAL——窄窗字面日期参进 chunk 排除;fixture 单行 < limit 时触发
    # 短缺回退(第二次无界调用·等价保证·readonly 车测锁)——此处只断言末次调用形
    assert captured["params"]["codes"] == ["000001.SZ"] and captured["params"]["limit"] == limit
    assert ":start_date" in captured["sql"] or "{bound}" not in captured["sql"]


def test_factor_returns_exact_path_is_single_exact_read(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []
    row = {"trade_date": date(2026, 7, 15), "factor": "style:size", "ret": 0.01}

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((sql, params))
        return [row]

    monkeypatch.setattr(factor_returns, "fetch_all", fake_fetch_all)
    assert factor_returns.factor_returns_as_of(date(2026, 7, 15), exact=True) == [row]
    assert len(calls) == 1
    assert "trade_date = :as_of" in calls[0][0]
    assert "DISTINCT ON" not in calls[0][0] and "LATERAL" not in calls[0][0]


def test_factor_returns_asof_resolves_skewed_dates_then_exact_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    t = date(2026, 7, 15)
    t_minus_3 = date(2026, 7, 10)
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_fetch_all(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append((sql, params))
        if "MAX(trade_date)" in sql:
            return [
                {"factor": "A", "trade_date": t},
                {"factor": "B", "trade_date": t_minus_3},
            ]
        # 精确日期批读会同时带回 A 的旧行；应用层必须按每因子目标日剔掉它。
        return [
            {"trade_date": t, "factor": "A", "ret": 0.10},
            {"trade_date": t_minus_3, "factor": "A", "ret": 0.05},
            {"trade_date": t_minus_3, "factor": "B", "ret": -0.20},
        ]

    monkeypatch.setattr(factor_returns, "fetch_all", fake_fetch_all)
    result = factor_returns.factor_returns_as_of(t, exact=False)

    assert result == [
        {"trade_date": t, "factor": "A", "ret": 0.10},
        {"trade_date": t_minus_3, "factor": "B", "ret": -0.20},
    ]
    assert len(calls) == 2
    assert "GROUP BY factor" in calls[0][0] and calls[0][1] == {"as_of": t}
    assert "trade_date = ANY(:target_dates)" in calls[1][0]
    assert calls[1][1] == {"target_dates": [t_minus_3, t]}
    assert all("DISTINCT ON" not in sql and "LATERAL" not in sql for sql, _ in calls)
