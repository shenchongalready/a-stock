"""⑳ 指数日线(全存)· provider 解析 + store SQL + 读路径分流 + 保鲜 last-wins + benchmark 归一。无真库。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import pytest

pytestmark = pytest.mark.unit


# ─────────────── provider:腾讯 fqkline 解析(close 第 3 位、源挂诚实空) ───────────────
import src.services.providers.tencent_index_kline_service as prov


def _fake_http(day_rows):
    return type("C", (), {"get_json": lambda self, url, **kw: {"data": {"sh000300": {"day": day_rows}}}})()


def test_provider_parses_close_at_third_position(monkeypatch):
    # day 序 = [日期, open, close, high, low, volume] —— close 在 index 2
    monkeypatch.setattr(prov, "get_shared_http_client", lambda: _fake_http([["2026-06-30", 3900.0, 3950.0, 3960.0, 3890.0, 1.2e8]]))
    rows = prov.fetch_index_daily("000300.SH", count=5)
    r = rows[0]
    assert r["close"] == 3950.0 and r["open"] == 3900.0 and r["high"] == 3960.0 and r["low"] == 3890.0  # close≠open
    assert r["ts_code"] == "000300.SH" and r["source"] == "tencent_fqkline" and r["trade_date"] == "2026-06-30"


def test_provider_source_down_returns_empty(monkeypatch):
    from src.infrastructure.http_client import HttpClientError

    def boom():
        return type("C", (), {"get_json": lambda self, url, **kw: (_ for _ in ()).throw(HttpClientError("down"))})()

    monkeypatch.setattr(prov, "get_shared_http_client", boom)
    assert prov.fetch_index_daily("000300.SH") == []  # 源挂→诚实空、不造假


def test_provider_unmappable_code_returns_empty():
    assert prov.fetch_index_daily("BADCODE") == []


# ─────────────── store:upsert last-wins SQL + list_index_daily SQL ───────────────
import src.repositories.timescale_historical_quote_write_mixin as wm
import src.repositories.timescale_historical_market_mixin as mm
from src.repositories.timescale_store import TimescaleHistoricalStore


def test_upsert_index_daily_last_wins_sql(monkeypatch):
    cap: list = []

    class _S:
        def execute(self, statement, params):
            cap.append((str(statement), params))

    @contextmanager
    def _scope():
        yield _S()

    monkeypatch.setattr(wm, "session_scope", _scope)
    n = TimescaleHistoricalStore().upsert_index_daily(
        [{"ts_code": "000300.sh", "trade_date": "2026-06-30", "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 9, "source": "tencent_fqkline"}]
    )
    assert n == 1
    sql, params = cap[0]
    assert "INSERT INTO ts_index_daily" in sql and "ON CONFLICT (ts_code, trade_date) DO UPDATE" in sql  # last-wins 保鲜
    assert "amount" not in sql and "adj" not in sql  # 无 amount/复权列
    assert params["ts_code"] == "000300.SH"  # 大写归一


def test_list_index_daily_reads_index_table(monkeypatch):
    cap: dict = {}
    monkeypatch.setattr(mm, "fetch_all", lambda sql, params: cap.update(sql=sql, params=params) or [{"ts_code": "000300.SH"}])
    out = TimescaleHistoricalStore().list_index_daily(ts_code="000300.sh", limit=5)
    assert "FROM ts_index_daily" in cap["sql"] and "ORDER BY trade_date DESC" in cap["sql"]
    assert cap["params"] == {"ts_code": "000300.SH", "limit": 5}
    assert out == [{"ts_code": "000300.SH"}]


# ─────────────── 读路径分流:_daily_closes 指数/个股两路 + list_daily_quotes routing ───────────────
import src.services.research_portfolio.backtest as bt
from src.services.market import index_daily_service as ids


def test_daily_closes_routes_index_and_stock_to_separate_tables(monkeypatch):
    calls: list = []

    def fake_fetch_all(sql, params):
        calls.append((sql, params))
        # 返回对应表的行
        code = params["ts_codes"][0]
        return [{"ts_code": code, "trade_date": date(2026, 1, 4), "close": 100}]

    monkeypatch.setattr(bt, "fetch_all", fake_fetch_all)
    out = bt._daily_closes(["000300.SH", "600000.SH"], start=date(2026, 1, 1), end=date(2026, 1, 31))
    joined = " ".join(sql for sql, _ in calls)
    assert "FROM ts_index_daily" in joined and "FROM ts_daily_quotes" in joined  # 两路各一表
    # 指数走 index 表、个股走 quotes 表(按 params 分)
    index_sql = next(sql for sql, p in calls if p["ts_codes"] == ["000300.SH"])
    stock_sql = next(sql for sql, p in calls if p["ts_codes"] == ["600000.SH"])
    assert "ts_index_daily" in index_sql and "ts_daily_quotes" in stock_sql
    assert set(out) == {"000300.SH", "600000.SH"}


def test_list_daily_quotes_routes_index_to_index_table(monkeypatch):
    from src.services.market import market_data_service as mds

    monkeypatch.setattr(mds._TIMESCALE_STORE, "list_index_daily", lambda **kw: [{"src": "index"}])
    monkeypatch.setattr(mds._TIMESCALE_STORE, "list_daily_quotes", lambda **kw: [{"src": "stock"}])
    assert mds.list_daily_quotes("000300.SH")[0]["src"] == "index"  # 指数→index 表
    assert mds.list_daily_quotes("600000.SH")[0]["src"] == "stock"  # 个股→quotes 表


# ─────────────── 保鲜 last-wins + degraded 诚实 ───────────────
def test_sync_index_daily_degraded_honest(monkeypatch):
    # 一码有数据、一码源挂 → degraded 诚实标、不造假。
    monkeypatch.setattr(ids, "fetch_index_daily", lambda code, **kw: [{"ts_code": code, "trade_date": "2026-06-30", "close": 1}] if code == "000300.SH" else [])
    monkeypatch.setattr(ids._STORE, "upsert_index_daily", lambda rows: len(rows))
    out = ids.sync_index_daily(codes=["000300.SH", "000905.SH"])
    assert out["synced_codes"] == 1 and out["degraded_codes"] == ["000905.SH"] and out["degraded"] is True


# ─────────────── benchmark 归一(不改算法、首日 close 为 base) ───────────────
def test_benchmark_curve_normalizes_to_first_close(monkeypatch):
    monkeypatch.setattr(
        bt, "_daily_closes",
        lambda codes, *, start, end: {"000300.SH": [{"trade_date": date(2026, 1, 4), "close": 100}, {"trade_date": date(2026, 1, 5), "close": 110}]},
    )
    out = bt._benchmark_curve("000300.SH", start=date(2026, 1, 1), end=date(2026, 1, 31))
    assert out["ts_code"] == "000300.SH"
    assert out["equity_curve"][0]["equity"] == 1.0  # 首日=base
    assert out["equity_curve"][1]["equity"] == pytest.approx(1.1)  # 110/100
