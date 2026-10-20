"""task#13 · upsert_daily_quotes jsonb_to_recordset 批量(照搬 PA-5-3 moneyflow 范式)。

真库逐位等价/锁/latency 是 Codex 门;此处证 wire 逻辑(克隆 PA-5-3 等价单测):>=20 走 jsonb_to_recordset
(recordset 列类型对齐表 numeric(20,4)/pct_chg numeric(20,8))+ Python 按 (ts_code,trade_date) 去重保
last-wins;<20 走 per-row;_daily_quote_params 共用 normalizer。
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date

import pytest

from src.repositories import timescale_historical_quote_write_mixin as qwm
from src.repositories.timescale_store import TimescaleHistoricalStore

pytestmark = pytest.mark.unit


class _FakeSession:
    def __init__(self):
        self.calls: list[tuple[str, object]] = []

    def execute(self, sql, params=None):
        statement = str(sql)
        self.calls.append((statement, params))
        if "SELECT status FROM data_coverage_summary_state" in statement:
            return _FakeResult([{"status": "PENDING"}])
        return _FakeResult([])


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return list(self._rows)

    def one_or_none(self):
        return self._rows[0] if self._rows else None


def _scope(session):
    @contextmanager
    def _cm():
        yield session

    return _cm


def _row(code: str, d: date, close: float, **extra):
    return {"ts_code": code, "trade_date": d, "open": 10.0, "high": 11.0, "low": 9.5,
            "close": close, "pre_close": 10.0, "pct_chg": 1.23456789, "vol": 100.0, "amount": 1000.0, **extra}


D = date(2026, 6, 26)


def test_batch_path_jsonb_recordset_typed_and_dedup_last_wins(monkeypatch):
    sess = _FakeSession()
    monkeypatch.setattr(qwm, "session_scope", _scope(sess))
    store = TimescaleHistoricalStore()

    # 25 行(>=20 → 批量);其中 000001.SZ@D 重复:close=10 然后 close=99(last 应胜)
    rows = [_row("000001.SZ", D, 10.0), _row("000001.SZ", D, 99.0)]
    rows += [_row(f"6005{i:02d}.SH", D, float(i)) for i in range(23)]

    n = store.upsert_daily_quotes(rows, ingest_batch_id="b1")

    assert n == 25  # 返回原始行数(非去重后)
    source_calls = [(sql, params) for sql, params in sess.calls if "INSERT INTO ts_daily_quotes" in sql]
    assert len(source_calls) == 1  # source 仍为单 INSERT；其余是同事务覆盖维护
    sql, params = source_calls[0]
    assert "jsonb_to_recordset(CAST(:payload AS jsonb))" in sql
    assert "pct_chg numeric(20,8)" in sql and "open numeric(20,4)" in sql and "amount numeric(20,4)" in sql
    assert "ON CONFLICT (ts_code, trade_date) DO UPDATE" in sql
    # 去重 last-wins:000001.SZ@D 只一条、close=99
    items = json.loads(params["payload"])
    dup = [x for x in items if x["ts_code"] == "000001.SZ" and str(x["trade_date"]).startswith("2026-06-26")]
    assert len(dup) == 1 and float(dup[0]["close"]) == 99.0
    assert len(items) == 24  # 25 行去重 1 个 → 24 唯一键


def test_per_row_path_below_threshold(monkeypatch):
    sess = _FakeSession()
    monkeypatch.setattr(qwm, "session_scope", _scope(sess))
    store = TimescaleHistoricalStore()

    rows = [_row(f"6005{i:02d}.SH", D, float(i)) for i in range(5)]  # <20 → per-row
    n = store.upsert_daily_quotes(rows, ingest_batch_id="b2")

    source_calls = [(sql, params) for sql, params in sess.calls if "INSERT INTO ts_daily_quotes" in sql]
    assert n == 5 and len(source_calls) == 5  # source 仍为 5 次 per-row execute
    sql, params = source_calls[0]
    assert "jsonb_to_recordset" not in sql and "VALUES (" in sql
    assert params["ts_code"] == "600500.SH" and params["ingest_batch_id"] == "b2"


def test_daily_quote_params_normalizer_uppercases_and_selects_columns():
    store = TimescaleHistoricalStore()
    p = store._daily_quote_params({"ts_code": "000001.sz", "trade_date": D, "close": 11.5, "pct_chg": 1.5, "junk": "x"})
    assert p["ts_code"] == "000001.SZ" and p["trade_date"] == D and p["close"] == 11.5
    assert "ingest_batch_id" not in p and "junk" not in p  # normalizer 不带 batch_id / 不漏无关键


def test_empty_payload_returns_zero(monkeypatch):
    sess = _FakeSession()
    monkeypatch.setattr(qwm, "session_scope", _scope(sess))
    n = TimescaleHistoricalStore().upsert_daily_quotes([{"ts_code": None}], ingest_batch_id="b3")
    assert n == 0 and sess.calls == []  # 全过滤 → 0、不开 session
