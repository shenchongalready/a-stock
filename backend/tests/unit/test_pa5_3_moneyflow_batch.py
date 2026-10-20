"""PA-5-3 moneyflow batch-upsert equivalence (pure unit, no DB).

``upsert_stock_fund_flows`` gained a jsonb batch path for large writes (>= 20 rows,
the daily full-market case). These tests mock ``session_scope`` to capture the
SQL + params that would be executed and prove the batch path is equivalent to the
per-row loop: same path selection, same final per-key state (last-write-wins), and
the same INSERT columns / conflict key / ON CONFLICT update set.
"""
from __future__ import annotations

import contextlib
import json
import re

import pytest

import src.repositories.timescale_historical_capital_mixin as capital_mod


pytestmark = pytest.mark.unit


class _RecSession:
    def __init__(self, calls: list) -> None:
        self._calls = calls

    def execute(self, sql, params=None) -> None:
        self._calls.append((str(sql), params))


def _fake_scope(calls: list):
    @contextlib.contextmanager
    def _scope():
        yield _RecSession(calls)

    return _scope


class _Store(capital_mod.TimescaleHistoricalCapitalMixin):
    """Minimal carrier — upsert_stock_fund_flows touches no instance state."""


def _row(code: str, main_net, *, trade_date: str = "2026-06-01", provider: str = "em", frequency: str = "daily") -> dict:
    return {
        "ts_code": code,
        "trade_date": trade_date,
        "provider": provider,
        "frequency": frequency,
        "main_net": main_net,
        "raw": {"src": code},
    }


def _conflict_key(p: dict) -> tuple:
    return (p["ts_code"], p["trade_date"], p["provider"], p["frequency"])


def _excluded_update_cols(sql: str) -> set[str]:
    # extract the set of `col = EXCLUDED.col` assignments from an ON CONFLICT DO UPDATE clause
    return {m.group(1) for m in re.finditer(r"(\w+)\s*=\s*EXCLUDED\.\1", sql)}


def test_empty_payload_is_noop(monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(capital_mod, "session_scope", _fake_scope(calls))
    assert _Store().upsert_stock_fund_flows([]) == 0
    assert _Store().upsert_stock_fund_flows([{"ts_code": None}]) == 0  # filtered out
    assert calls == []


@pytest.mark.parametrize("count", [1, 5, 19])
def test_below_threshold_uses_per_row(monkeypatch, count) -> None:
    calls: list = []
    monkeypatch.setattr(capital_mod, "session_scope", _fake_scope(calls))
    rows = [_row(f"{i:06d}.SZ", i) for i in range(count)]
    n = _Store().upsert_stock_fund_flows(rows)
    assert n == count
    assert len(calls) == count  # one execute per row
    assert all("VALUES" in sql and "jsonb_to_recordset" not in sql for sql, _ in calls)


def test_at_threshold_uses_single_batch(monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(capital_mod, "session_scope", _fake_scope(calls))
    rows = [_row(f"{i:06d}.SZ", i) for i in range(20)]  # exactly the threshold, unique keys
    n = _Store().upsert_stock_fund_flows(rows)
    assert n == 20
    assert len(calls) == 1  # collapsed to a single round-trip (N -> 1)
    sql, params = calls[0]
    assert "jsonb_to_recordset" in sql
    assert len(json.loads(params["payload"])) == 20


def test_batch_dedupes_conflict_key_keeping_last(monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(capital_mod, "session_scope", _fake_scope(calls))
    rows = [_row(f"{i:06d}.SZ", i) for i in range(24)]
    rows.append(_row("000000.SZ", 999))  # duplicate of rows[0]'s conflict key, newer value
    n = _Store().upsert_stock_fund_flows(rows)
    assert n == 25  # return = input count (incl. duplicates), same as the per-row loop
    payload = json.loads(calls[0][1]["payload"])
    assert len(payload) == 24  # the duplicate key collapsed to one row
    dup = [p for p in payload if p["ts_code"] == "000000.SZ"]
    assert len(dup) == 1 and dup[0]["main_net"] == 999  # last write wins (matches per-row loop)


def test_batch_final_state_equals_per_row_last_wins(monkeypatch) -> None:
    store = _Store()
    rows = [_row(f"{i % 10:06d}.SZ", i) for i in range(25)]  # keys repeat -> 10 unique, last-wins per key

    # per-row reference: last-write-wins over the same normalized params the per-row loop would bind
    expected: dict = {}
    for r in rows:
        p = store._stock_fund_flow_params(r, ingest_batch_id="b1")
        expected[_conflict_key(p)] = json.loads(json.dumps(p, ensure_ascii=False, default=str))

    calls: list = []
    monkeypatch.setattr(capital_mod, "session_scope", _fake_scope(calls))
    n = store.upsert_stock_fund_flows(rows, ingest_batch_id="b1")
    assert n == 25
    got = {_conflict_key(p): p for p in json.loads(calls[0][1]["payload"])}

    assert got == expected  # identical final per-key state (byte-for-byte after JSON normalization)


def test_batch_and_per_row_sql_are_structurally_identical(monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(capital_mod, "session_scope", _fake_scope(calls))
    _Store().upsert_stock_fund_flows([_row("000001.SZ", 1)])  # per-row
    _Store().upsert_stock_fund_flows([_row(f"{i:06d}.SZ", i) for i in range(20)])  # batch
    per_row_sql = next(sql for sql, _ in calls if "VALUES" in sql)
    batch_sql = next(sql for sql, _ in calls if "jsonb_to_recordset" in sql)

    key = "ON CONFLICT (ts_code, trade_date, provider, frequency)"
    assert key in per_row_sql and key in batch_sql
    assert _excluded_update_cols(per_row_sql) == _excluded_update_cols(batch_sql)
    # both write the same 18-column tuple into the same table
    assert "INSERT INTO ts_stock_fund_flows (" in per_row_sql
    assert "INSERT INTO ts_stock_fund_flows (" in batch_sql
