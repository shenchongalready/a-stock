"""⑲ 龙虎榜席位(存表 B)· provider 两报表解析 + service 读表→miss on-demand + desk 追踪 + store SQL。无真库。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import pytest

import src.services.providers.eastmoney_dragon_tiger_seats_service as prov
import src.services.market.dragon_tiger_seats_service as svc

pytestmark = pytest.mark.unit


# ─────────────── provider:BUY+SELL 两报表、is_institution、金额元 ───────────────
def test_fetch_seats_parses_two_reports_and_institution(monkeypatch):
    calls: list = []

    def fake_dc(report, **kwargs):
        calls.append(report)
        if "BUY" in report:
            return {"result": {"data": [{"OPERATEDEPT_NAME": "机构专用", "BUY": 5.2e7, "SELL": 0, "NET": 5.2e7, "OPERATEDEPT_CODE": "0"}]}}
        return {"result": {"data": [{"OPERATEDEPT_NAME": "国君上海", "BUY": 0, "SELL": 3e7, "NET": -3e7, "OPERATEDEPT_CODE": "12"}]}}

    monkeypatch.setattr(prov, "eastmoney_datacenter", fake_dc)
    out = prov.fetch_seats("600000.SH", "2026-06-30")
    assert len(calls) == 2 and any("BUY" in c for c in calls) and any("SELL" in c for c in calls)  # 买卖各一报表
    b = out["buy"][0]
    assert b["is_institution"] is True and b["buy_amt"] == 5.2e7 and b["side"] == "buy" and b["seat_rank"] == 1  # 元、机构、rank
    assert out["sell"][0]["is_institution"] is False and out["sell"][0]["side"] == "sell"


def test_fetch_seats_side_empty_on_source_down(monkeypatch):
    def fake_dc(report, **kwargs):
        if "BUY" in report:
            return {"result": {"data": [{"OPERATEDEPT_NAME": "x", "BUY": 1, "OPERATEDEPT_CODE": "0"}]}}
        raise RuntimeError("down")

    monkeypatch.setattr(prov, "eastmoney_datacenter", fake_dc)
    out = prov.fetch_seats("600000.SH", "2026-06-30")
    assert len(out["buy"]) == 1 and out["sell"] == []  # sell 源挂→诚实空、buy 正常


# ─────────────── service:读表→miss on-demand 落表 ───────────────
def test_seats_table_hit_no_fetch(monkeypatch):
    monkeypatch.setattr(svc._STORE, "list_seats_by_stock", lambda **k: [{"side": "buy", "seat_rank": 1, "seat_name": "A"}, {"side": "sell", "seat_rank": 1, "seat_name": "B"}])
    monkeypatch.setattr(svc, "fetch_seats", lambda *a, **k: (_ for _ in ()).throw(AssertionError("表命中不该 on-demand fetch")))
    out = svc.dragon_tiger_seats(ts_code="600000.SH", trade_date="2026-06-30")
    assert out["available"] is True and len(out["buy"]) == 1 and len(out["sell"]) == 1
    assert out["amount_unit"] == "yuan" and "收盘后发布" in out["as_of_note"]  # 诚实:单位 + as-of


def test_seats_miss_fetches_and_stores(monkeypatch):
    state = {"stored": False}
    monkeypatch.setattr(svc._STORE, "list_seats_by_stock", lambda **k: [{"side": "buy", "seat_rank": 1, "seat_name": "A"}] if state["stored"] else [])
    monkeypatch.setattr(svc, "fetch_seats", lambda code, td: {"buy": [{"side": "buy", "seat_rank": 1, "seat_name": "A"}], "sell": []})
    monkeypatch.setattr(svc._STORE, "upsert_dragon_tiger_seats", lambda rows: state.__setitem__("stored", True) or len(rows))
    out = svc.dragon_tiger_seats(ts_code="600000.SH", trade_date="2026-06-30")
    assert state["stored"] is True and out["available"] is True  # miss→on-demand 拉+落表


def test_seats_resolves_latest_billboard_date(monkeypatch):
    monkeypatch.setattr(svc, "fetch_val", lambda sql, params: date(2026, 6, 25))
    monkeypatch.setattr(svc._STORE, "list_seats_by_stock", lambda **k: [{"side": "buy", "seat_rank": 1}])
    monkeypatch.setattr(svc, "fetch_seats", lambda *a, **k: {"buy": [], "sell": []})
    out = svc.dragon_tiger_seats(ts_code="600000.SH")  # 省 trade_date
    assert out["trade_date"] == "2026-06-25"  # → 该股最近上榜日


def test_seats_no_billboard_record(monkeypatch):
    monkeypatch.setattr(svc, "fetch_val", lambda sql, params: None)
    out = svc.dragon_tiger_seats(ts_code="600000.SH")
    assert out["available"] is False and out["trade_date"] is None  # 无上榜→诚实空、不造假


def test_sync_all_billboard_stocks_degraded_honest(monkeypatch):
    # sync 现走 by_date 单拉(非 per-股);600000 有席位、000001 无→degraded。
    monkeypatch.setattr(svc, "_billboard_stocks_on", lambda d: ["600000.SH", "000001.SZ"])
    monkeypatch.setattr(svc, "fetch_seats_by_date", lambda td: {"600000.SH": {"buy": [{"side": "buy", "seat_rank": 1}], "sell": []}})
    monkeypatch.setattr(svc._STORE, "upsert_dragon_tiger_seats", lambda rows: len(rows))
    out = svc.sync_dragon_tiger_seats("2026-06-30")
    assert out["stocks"] == 2 and out["seats_upserted"] == 1 and out["degraded_codes"] == ["000001.SZ"] and out["degraded"] is True


def test_desk_appearances_tracking(monkeypatch):
    monkeypatch.setattr(svc._STORE, "list_appearances_by_desk", lambda **k: [{"ts_code": "600000.SH", "trade_date": "2026-06-30", "seat_name": "游资X"}])
    out = svc.desk_appearances(seat_name="游资X")
    assert out["count"] == 1 and out["seat_name"] == "游资X" and out["appearances"][0]["ts_code"] == "600000.SH"


# ─────────────── store:upsert last-wins SQL ───────────────
import src.repositories.timescale_historical_capital_mixin as cm
from src.repositories.timescale_store import TimescaleHistoricalStore


def test_upsert_seats_last_wins_sql(monkeypatch):
    cap: list = []

    class _S:
        def execute(self, statement, params):
            cap.append((str(statement), params))

    @contextmanager
    def _scope():
        yield _S()

    monkeypatch.setattr(cm, "session_scope", _scope)
    n = TimescaleHistoricalStore().upsert_dragon_tiger_seats(
        [{"ts_code": "600000.sh", "trade_date": "2026-06-30", "side": "buy", "seat_rank": 1, "seat_name": "机构专用", "buy_amt": 5.2e7, "sell_amt": 0, "net": 5.2e7, "is_institution": True, "source": "eastmoney_billboard_detail"}]
    )
    assert n == 1
    sql, params = cap[0]
    assert "INSERT INTO ts_dragon_tiger_seats" in sql and "ON CONFLICT (ts_code, trade_date, side, seat_rank) DO UPDATE" in sql
    assert params["ts_code"] == "600000.SH" and params["side"] == "buy" and params["is_institution"] is True
