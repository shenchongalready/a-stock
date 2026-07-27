"""席位按日拉提速 · fetch_seats_by_date 一次拉多股(N 股~2 调非 2N)+ 分组/rank + sync 走 by_date。无真库。"""
from __future__ import annotations

import pytest

import src.services.providers.eastmoney_dragon_tiger_seats_service as prov
import src.services.market.dragon_tiger_seats_service as svc

pytestmark = pytest.mark.unit


def test_by_date_groups_multi_stock_two_calls(monkeypatch):
    calls: list = []

    def fake_dc(report, *, page_number=1, **kwargs):
        calls.append(report)
        if "BUY" in report:
            return {"result": {"pages": 1, "data": [
                {"SECURITY_CODE": "600000", "OPERATEDEPT_NAME": "机构专用", "BUY": 5e7, "OPERATEDEPT_CODE": "0"},
                {"SECURITY_CODE": "600000", "OPERATEDEPT_NAME": "游资A", "BUY": 3e7, "OPERATEDEPT_CODE": "9"},
                {"SECURITY_CODE": "000001", "OPERATEDEPT_NAME": "游资B", "BUY": 2e7, "OPERATEDEPT_CODE": "8"},
            ]}}
        return {"result": {"pages": 1, "data": [{"SECURITY_CODE": "688001", "OPERATEDEPT_NAME": "卖方", "SELL": 1e7, "OPERATEDEPT_CODE": "0"}]}}

    monkeypatch.setattr(prov, "eastmoney_datacenter", fake_dc)
    out = prov.fetch_seats_by_date("2026-06-30")
    assert len(calls) == 2  # N=3 股只 2 调(buy+sell 各一)、非 6(2N)
    assert [s["seat_rank"] for s in out["600000.SH"]["buy"]] == [1, 2]  # per-code 内 re-rank
    assert out["600000.SH"]["buy"][0]["is_institution"] is True and out["600000.SH"]["buy"][0]["buy_amt"] == 5e7
    assert "000001.SZ" in out and out["688001.SH"]["sell"][0]["seat_name"] == "卖方"  # code→ts_code 分组


def test_by_date_paginates(monkeypatch):
    monkeypatch.setattr(prov, "_SEAT_PAGE_SIZE", 2)
    calls: list = []

    def fake_dc(report, *, page_number=1, **kwargs):
        calls.append((report, page_number))
        if "BUY" in report:
            if page_number == 1:
                return {"result": {"data": [{"SECURITY_CODE": "600000", "BUY": 1, "OPERATEDEPT_CODE": "0"}, {"SECURITY_CODE": "600001", "BUY": 1, "OPERATEDEPT_CODE": "0"}]}}  # 满页(2)→继续
            return {"result": {"data": [{"SECURITY_CODE": "600002", "BUY": 1, "OPERATEDEPT_CODE": "0"}]}}  # 短页→停
        return {"result": {"data": []}}

    monkeypatch.setattr(prov, "eastmoney_datacenter", fake_dc)
    out = prov.fetch_seats_by_date("2026-06-30")
    assert [p for r, p in calls if "BUY" in r] == [1, 2]  # buy 真翻页(短页停)
    assert len(out) == 3  # 3 股全拉


def test_by_date_side_skipped_on_source_down(monkeypatch):
    def fake_dc(report, **kwargs):
        if "BUY" in report:
            return {"result": {"pages": 1, "data": [{"SECURITY_CODE": "600000", "BUY": 1, "OPERATEDEPT_CODE": "0"}]}}
        raise RuntimeError("sell down")

    monkeypatch.setattr(prov, "eastmoney_datacenter", fake_dc)
    out = prov.fetch_seats_by_date("2026-06-30")
    assert out["600000.SH"]["buy"] and out["600000.SH"]["sell"] == []  # sell 源挂→略过、buy 正常


def test_sync_uses_by_date_single_pull_not_per_stock(monkeypatch):
    by_date_calls = {"n": 0}

    def fake_by_date(td):
        by_date_calls["n"] += 1
        return {"600000.SH": {"buy": [{"side": "buy", "seat_rank": 1}], "sell": []}, "000001.SZ": {"buy": [{"side": "buy", "seat_rank": 1}], "sell": []}}

    monkeypatch.setattr(svc, "fetch_seats_by_date", fake_by_date)
    monkeypatch.setattr(svc, "_billboard_stocks_on", lambda d: ["600000.SH", "000001.SZ", "600519.SH"])  # 600519 无席位
    monkeypatch.setattr(svc._STORE, "upsert_dragon_tiger_seats", lambda rows: len(rows))
    monkeypatch.setattr(svc, "fetch_seats", lambda *a, **k: (_ for _ in ()).throw(AssertionError("sync 不该 per-股 fetch")))

    out = svc.sync_dragon_tiger_seats("2026-06-30")
    assert by_date_calls["n"] == 1  # 一次 by_date 拉全、非 per-股 fetch_seats
    assert out["stocks"] == 3 and out["seats_upserted"] == 2  # 2 股各 1 席位
    assert out["degraded_codes"] == ["600519.SH"] and out["degraded"] is True  # 上榜但无席位→degraded 诚实
