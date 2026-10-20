"""DRAGON-TIGER-SYNC-NO-PAGINATE · fetch_dragon_tiger 真分页拉全窗口(修「重日漏 >50 上榜股」完整性 bug)。无真库。"""
from __future__ import annotations

import pytest

import src.services.market.dragon_tiger_market_service as dt

pytestmark = pytest.mark.unit


def test_paginates_all_pages_and_persists_full(monkeypatch):
    fetched_pages: list = []

    def fake_dc(report, *, page_number=1, page_size=500, **kwargs):
        fetched_pages.append(page_number)
        # result.pages=3、每页 30 行 → 全窗口 90 条(远 >page_size 50);证不再只首页。
        return {
            "result": {
                "pages": 3,
                "data": [
                    {"SECURITY_CODE": f"{page_number:02d}{i:04d}", "TRADE_DATE": "2026-06-30", "SECURITY_NAME_ABBR": "x"}
                    for i in range(30)
                ],
            }
        }

    persisted: dict = {}
    monkeypatch.setattr(dt, "eastmoney_datacenter", fake_dc)
    monkeypatch.setattr(dt, "_persist_dragon_tiger", lambda items: persisted.update(n=len(items)) or len(items))

    out = dt.fetch_dragon_tiger(days_back=5, page_size=50)

    assert fetched_pages == [1, 2, 3]  # 真翻页(result.pages 精确停),非只首页
    assert persisted["n"] == 90 and out["total"] == 90  # **持久化全 90 条(>50)**、total 真全
    assert len(out["items"]) == 50  # 显示切片保 page_size 语义(不撑爆前端)


def test_pagination_stops_on_short_page_without_pages_field(monkeypatch):
    monkeypatch.setattr(dt, "_SUMMARY_FETCH_PAGE_SIZE", 2)  # 小页便于测停止条件
    pages_hit: list = []

    def fake_dc(report, *, page_number=1, page_size=2, **kwargs):
        pages_hit.append(page_number)
        if page_number == 1:
            return {"result": {"data": [{"SECURITY_CODE": "600001", "TRADE_DATE": "2026-06-30"}, {"SECURITY_CODE": "600002", "TRADE_DATE": "2026-06-30"}]}}  # 满页(2)→继续
        return {"result": {"data": [{"SECURITY_CODE": "600003", "TRADE_DATE": "2026-06-30"}]}}  # 短页(1)→停

    monkeypatch.setattr(dt, "eastmoney_datacenter", fake_dc)
    monkeypatch.setattr(dt, "_persist_dragon_tiger", lambda items: len(items))

    out = dt.fetch_dragon_tiger(days_back=5, page_size=50)
    assert pages_hit == [1, 2] and out["total"] == 3  # 无 result.pages 时按「本页<page_size」停


def test_single_page_still_works(monkeypatch):
    monkeypatch.setattr(dt, "eastmoney_datacenter", lambda report, **k: {"result": {"pages": 1, "data": [{"SECURITY_CODE": "600000", "TRADE_DATE": "2026-06-30"}]}})
    monkeypatch.setattr(dt, "_persist_dragon_tiger", lambda items: len(items))
    out = dt.fetch_dragon_tiger(days_back=5, page_size=50)
    assert out["total"] == 1 and len(out["items"]) == 1  # 单页(≤50)不回归
