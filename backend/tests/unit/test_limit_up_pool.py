"""Part C 涨停板池 · push2ex 解析 + THS 原因解析 + 二源合并标 source + 短 TTL。无真库。"""
from __future__ import annotations

import pytest

import src.services.providers.eastmoney_zt_pool_service as zt
import src.services.providers.ths_limit_up_reason_service as ths
import src.services.market.limit_up_pool_service as svc

pytestmark = pytest.mark.unit


# ─────────────── 东财 push2ex 解析 ───────────────
def test_zt_pool_parses_price_time_zttj_and_ts_code(monkeypatch):
    monkeypatch.setattr(
        zt, "eastmoney_get_json",
        lambda url, **k: {"data": {"pool": [{"c": "600000", "n": "浦发", "p": 9320, "ztp": 9350, "zdp": 10.01, "lbc": 3, "fbt": 93015, "lbt": 143000, "fund": 5.2e8, "zbc": 1, "hs": 8.5, "hybk": "银行", "zttj": {"days": 5, "ct": 3}, "ltsz": 1.2e11}]}},
    )
    res = zt.fetch_zt_pool("20260701", tier="zt")
    assert res["degraded"] is False
    r = res["items"][0]
    assert r["price"] == 9.32 and r["limit_up_price"] == 9.35  # ÷1000
    assert r["first_seal"] == "09:30:15" and r["last_seal"] == "14:30:00"  # HHMMSS
    assert r["zt_stat"] == "5天3板" and r["limit_days"] == 3
    assert r["seal_fund"] == 5.2e8 and r["ts_code"] == "600000.SH" and r["source"] == "eastmoney_push2ex"  # 封单元


def test_zb_uses_fbt_sort_not_fund():
    # 回炉根因:ZB 用 fund:asc 致 tc>0 但 pool=[];参考实证 ZB 同用 fbt:asc。
    assert zt._ENDPOINTS["zb"] == ("getTopicZBPool", "fbt:asc")


def test_code_to_ts_code_suffix():
    assert zt.code_to_ts_code("600000") == "600000.SH"
    assert zt.code_to_ts_code("000001") == "000001.SZ" and zt.code_to_ts_code("300750") == "300750.SZ"
    assert zt.code_to_ts_code("830000") == "830000.BJ"


def test_zt_pool_degraded_when_tc_positive_but_pool_empty(monkeypatch):
    # 炸板池现症:服务端声称 tc=74 但 pool=[] → degraded(禁上层显 count=0)。
    monkeypatch.setattr(zt, "eastmoney_get_json", lambda url, **k: {"data": {"pool": [], "tc": 74}})
    res = zt.fetch_zt_pool("20260701", tier="zb")
    assert res["items"] == [] and res["tc"] == 74 and res["degraded"] is True


def test_zt_pool_not_degraded_when_tc_zero_and_empty(monkeypatch):
    # tc=0 且空 = 该日无记录(合法、非 degraded)。
    monkeypatch.setattr(zt, "eastmoney_get_json", lambda url, **k: {"data": {"pool": [], "tc": 0}})
    res = zt.fetch_zt_pool("20260701", tier="zt")
    assert res["items"] == [] and res["degraded"] is False


def test_zt_pool_degraded_on_source_down(monkeypatch):
    monkeypatch.setattr(zt, "eastmoney_get_json", lambda url, **k: (_ for _ in ()).throw(RuntimeError("down")))
    res = zt.fetch_zt_pool("20260701")
    assert res["items"] == [] and res["degraded"] is True  # 源挂也 degraded、非 count=0


# ─────────────── THS 涨停原因 ───────────────
def test_ths_reason_parses_unix_time_and_maps_ts_code(monkeypatch):
    monkeypatch.setattr(
        ths, "get_shared_http_client",
        lambda: type("C", (), {"get_json": lambda self, u, **k: {"data": {"info": [{"code": "600000", "reason_type": "银行+化债", "limit_up_type": "换手板", "limit_up_suc_rate": 0.75, "first_limit_up_time": 1782000000}]}}})(),
    )
    out = ths.fetch_limit_up_reasons("20260701")
    assert "600000.SH" in out
    r = out["600000.SH"]
    assert r["reason_type"] == "银行+化债" and r["limit_up_type"] == "换手板" and r["suc_rate"] == 0.75
    assert r["first_limit_up_time"] is not None and r["source"] == "ths_10jqka"  # unix秒→HMS


def test_ths_reason_empty_on_source_down(monkeypatch):
    from src.infrastructure.http_client import HttpClientError

    monkeypatch.setattr(ths, "get_shared_http_client", lambda: type("C", (), {"get_json": lambda self, u, **k: (_ for _ in ()).throw(HttpClientError("x"))})())
    assert ths.fetch_limit_up_reasons("20260701") == {}  # 诚实降级、不阻断主池


# ─────────────── service 合并 + 标 source + 短 TTL ───────────────
def test_service_merges_two_sources_and_tags_source_and_ttl(monkeypatch):
    monkeypatch.setattr(svc, "fetch_zt_pool", lambda date, *, tier: {"items": [{"ts_code": "600000.SH", "name": "浦发", "price": 9.32, "source": "eastmoney_push2ex"}], "tc": 1, "degraded": False})
    monkeypatch.setattr(svc, "fetch_limit_up_reasons", lambda date: {"600000.SH": {"reason_type": "银行+化债", "limit_up_type": "换手板", "suc_rate": 0.8, "first_limit_up_time": "09:30:15", "source": "ths_10jqka"}})
    cap: dict = {}
    monkeypatch.setattr(svc, "get_or_set_json", lambda key, producer, *, ttl_seconds: cap.update(key=key, ttl=ttl_seconds) or producer())

    out = svc.limit_up_pool(date_str="2026-07-01", tier="zt")

    assert cap["ttl"] == 45 and "limit_up_pool:zt:20260701" == cap["key"]  # 短 TTL(非日)、date 归一去横杠
    assert out["count"] == 1 and out["available"] is True and out["degraded"] is False
    row = out["items"][0]
    assert row["reason_type"] == "银行+化债" and row["reason_source"] == "ths_10jqka"  # 逐字段标 source
    assert out["sources"] == {"pool": "eastmoney_push2ex", "reason": "ths_10jqka"}
    assert out["as_of_note"] and out["fetched_at"] and out["reason_available"] is True  # 诚实:as-of 快照 + 时间


def test_service_degraded_hides_count_not_zero(monkeypatch):
    # 命门:tc>0 但 pool 空 → count=None(禁显 0)、available=false、as_of_note 源异、tc 透明。
    monkeypatch.setattr(svc, "fetch_zt_pool", lambda date, *, tier: {"items": [], "tc": 74, "degraded": True})
    reasons_called: list = []
    monkeypatch.setattr(svc, "fetch_limit_up_reasons", lambda date: reasons_called.append(1) or {})
    monkeypatch.setattr(svc, "get_or_set_json", lambda key, producer, *, ttl_seconds: producer())

    out = svc.limit_up_pool(date_str="20260701", tier="zb")
    assert out["count"] is None and out["available"] is False and out["degraded"] is True  # 禁显 count=0
    assert out["tc"] == 74 and out["items"] == []  # tc 透明(有 74 却没返)
    assert "源异" in out["as_of_note"] and reasons_called == []  # 源异不再配题材


def test_service_reason_none_when_ths_unavailable(monkeypatch):
    monkeypatch.setattr(svc, "fetch_zt_pool", lambda date, *, tier: {"items": [{"ts_code": "600000.SH", "source": "eastmoney_push2ex"}], "tc": 1, "degraded": False})
    monkeypatch.setattr(svc, "fetch_limit_up_reasons", lambda date: {})  # THS 挂
    monkeypatch.setattr(svc, "get_or_set_json", lambda key, producer, *, ttl_seconds: producer())

    out = svc.limit_up_pool(date_str="20260701")
    assert out["sources"]["reason"] is None and out["reason_available"] is False  # 诚实标 THS 不可用
    assert out["count"] == 1 and out["available"] is True  # 主池正常(THS 挂不影响 count)
    assert "reason_type" not in out["items"][0]  # 无 THS → 不塞题材(不造假)


def test_service_invalid_tier_falls_back_to_zt(monkeypatch):
    monkeypatch.setattr(svc, "fetch_zt_pool", lambda date, *, tier: {"items": [{"ts_code": "X", "source": "eastmoney_push2ex", "_tier": tier}], "tc": 1, "degraded": False})
    monkeypatch.setattr(svc, "fetch_limit_up_reasons", lambda date: {})
    monkeypatch.setattr(svc, "get_or_set_json", lambda key, producer, *, ttl_seconds: producer())
    out = svc.limit_up_pool(date_str="20260701", tier="garbage")
    assert out["tier"] == "zt"  # 非法 tier 回落
