"""FUNDFLOW-CHAIN(2026-07-15):行业资金流四级备胎链——clist(主)→ ths hyzjl(一备·
degraded_semantics)→ stockstar(末备·null 不补造)→ last-good cache(终兜底·stale_cache)。
★口径红线:备胎径 main_net_pct 恒 null 不补造·绝不拿第三方冒充东财口径(strict 径跳第三方)。
无真库无网(HTTP/cache 全桩;hyzjl HTTP 层待 Codex-DB 请求构造·经 fetch_page 注入点测映射)。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import src.services.market.dragon_tiger_market_service as svc
import src.services.providers.ths_industry_fund_flow_service as ths

pytestmark = pytest.mark.unit


class _CacheRead:
    def __init__(self, hit: bool, value=None):
        self.hit = hit
        self.value = value
        self.error = None


def _wire(monkeypatch, *, clist=None, hyzjl=None, stockstar=None, cached=None):
    """四级桩:None=该级抛异常;cache 捕 set 调用。"""
    calls = {"set": [], "hyzjl": 0, "stockstar": 0}

    def fake_clist(url, referer=None):
        if clist is None:
            raise RuntimeError("eastmoney down")
        return clist

    def fake_hyzjl(*, page_size):
        calls["hyzjl"] += 1
        if hyzjl is None:
            raise ths.ThsIndustryFundFlowError("hyzjl down")
        return hyzjl

    def fake_stockstar():
        calls["stockstar"] += 1
        if stockstar is None:
            raise RuntimeError("stockstar down")
        return stockstar

    monkeypatch.setattr(svc, "eastmoney_get_json", fake_clist)
    monkeypatch.setattr(svc, "fetch_ths_industry_fund_flow", fake_hyzjl)
    monkeypatch.setattr(svc, "_http_get_stockstar_html", fake_stockstar)
    monkeypatch.setattr(svc, "_parse_stockstar_industry", lambda html, page_size: html)  # 桩直传行
    monkeypatch.setattr(svc, "cache_get_json", lambda key: _CacheRead(cached is not None, cached))
    monkeypatch.setattr(svc, "cache_set_json", lambda key, value, *, ttl_seconds: calls["set"].append((key, value, ttl_seconds)) or True)
    monkeypatch.setattr(
        svc,
        "load_live_success",
        lambda _key, producer, **_kwargs: SimpleNamespace(value=producer(), hit=False),
    )
    return calls


_CLIST_PAYLOAD = {"data": {"diff": [
    {"f12": "BK1036", "f14": "半导体", "f3": 2.5, "f62": 1.2e9, "f184": 5.1, "f66": 8.8e8, "f128": "中芯国际"},
]}}
_HYZJL_ITEMS = [{"code": "ths_hyzjl-1", "name": "医疗服务", "pct_chg": 5.51, "main_net_amt": 1.604e9,
                 "main_net_pct": None, "super_big_net": None, "leader_name": "万邦医药", "leader_pct_chg": 10.0}]
_STOCKSTAR_ITEMS = [{"code": "A", "name": "酿酒", "pct_chg": None, "main_net_amt": 2.0e8,
                     "main_net_pct": None, "super_big_net": 1.0e8, "leader_name": None}]


# ─────────────── 链降级顺序 ───────────────
def test_clist_success_is_live_and_stores_last_good(monkeypatch):
    calls = _wire(monkeypatch, clist=_CLIST_PAYLOAD)
    out = svc.fetch_industry_fund_flow(page_size=30)
    assert out["source"] == "eastmoney_push2" and out["source_quality"] == "live"
    assert out["items"][0]["main_net_pct"] == 5.1  # 东财全口径(f184)
    assert calls["hyzjl"] == 0 and calls["stockstar"] == 0  # 主源成功不误降
    (key, value, ttl) = calls["set"][0]  # clist 成功 → last-good 存(带 fetched_at)
    assert "industry_fund_flow" in key and value["items"] and value["fetched_at"] and ttl == 24 * 3600


def test_clist_down_falls_to_hyzjl_with_degraded_semantics(monkeypatch):
    calls = _wire(monkeypatch, hyzjl=_HYZJL_ITEMS)
    out = svc.fetch_industry_fund_flow(page_size=30)
    assert out["source"] == "ths_hyzjl" and out["source_quality"] == "degraded_semantics"
    assert out["items"][0]["main_net_pct"] is None  # ★口径红线:不补造
    assert out["error"] and "eastmoney" in out["error"]
    assert not calls["set"]  # 备胎成功不写 last-good(cache 只存东财口径)


def test_hyzjl_down_falls_to_stockstar(monkeypatch):
    calls = _wire(monkeypatch, stockstar=_STOCKSTAR_ITEMS)
    out = svc.fetch_industry_fund_flow(page_size=30)
    assert out["source"] == "stockstar_fallback" and out["source_quality"] == "degraded_semantics"
    assert out["items"][0]["pct_chg"] is None and out["items"][0]["main_net_pct"] is None  # 缺字段恒 null
    assert calls["hyzjl"] == 1  # 一备先于末备被尝试


def test_all_down_returns_stale_cache_with_original_fetched_at(monkeypatch):
    _wire(monkeypatch, cached={"items": _CLIST_PAYLOAD["data"]["diff"], "fetched_at": "2026-07-15T09:30:00"})
    out = svc.fetch_industry_fund_flow(page_size=30)
    assert out["source_quality"] == "stale_cache" and out["source"] == "eastmoney_push2"
    assert out["fetched_at"] == "2026-07-15T09:30:00"  # 原抓取时刻·不冒充新鲜
    assert out["error"] and "ths_hyzjl" in out["error"] and "stockstar" in out["error"]


def test_all_down_no_cache_is_honest_unavailable(monkeypatch):
    _wire(monkeypatch)
    out = svc.fetch_industry_fund_flow(page_size=30)
    assert out["items"] == [] and out["source"] == "none" and out["source_quality"] == "unavailable"


def test_strict_eastmoney_skips_third_party_straight_to_cache(monkeypatch):
    # 需严格东财口径:clist 失败不碰第三方(净额口径不可混)→ 直接 last-good
    calls = _wire(monkeypatch, hyzjl=_HYZJL_ITEMS, stockstar=_STOCKSTAR_ITEMS,
                  cached={"items": [{"name": "x"}], "fetched_at": "2026-07-15T09:30:00"})
    out = svc.fetch_industry_fund_flow(page_size=30, strict_eastmoney=True)
    assert out["source_quality"] == "stale_cache"
    assert calls["hyzjl"] == 0 and calls["stockstar"] == 0  # 第三方零触碰


# ─────────────── hyzjl 字段映射与分页(fetch_page 注入桩) ───────────────
def test_hyzjl_mapping_to_items_shape_null_not_fabricated():
    raw = [{"industry_name": "医疗服务", "pct_chg": "5.51", "net_amount": 1.604e9,
            "leader_name": "万邦医药", "leader_pct_chg": "10.00", "company_count": 118}]
    items = ths.fetch_ths_industry_fund_flow(page_size=30, fetch_page=lambda page: {"rows": raw, "total_pages": 1})
    (item,) = items
    assert item["name"] == "医疗服务" and item["pct_chg"] == 5.51
    assert item["main_net_amt"] == 1.604e9  # 净额原义(响应级 degraded_semantics 声明口径)
    assert item["main_net_pct"] is None and item["super_big_net"] is None  # ★不补造
    assert item["leader_name"] == "万邦医药" and item["leader_pct_chg"] == 10.0
    assert item["code"] == "ths_hyzjl-1"  # 无行业代码 → 合成(对齐 stockstar 模式)


def test_hyzjl_pagination_driven_by_page_info_and_sorts_by_net():
    pages = {1: {"rows": [{"industry_name": f"行业{i}", "net_amount": i * 1e6} for i in range(1, 51)], "total_pages": 2},
             2: {"rows": [{"industry_name": "尾页", "net_amount": 9.9e9}], "total_pages": 2}}
    fetched: list[int] = []

    def fetch_page(page):
        fetched.append(page)
        return pages.get(page, {"rows": [], "total_pages": 2})

    items = ths.fetch_ths_industry_fund_flow(page_size=100, fetch_page=fetch_page)
    assert fetched == [1, 2]  # span.page_info "1/2" 驱动(探针:page1=50 行·page2=40)
    assert len(items) == 51 and items[0]["name"] == "尾页"  # 全页合并按净额降序

    fetched.clear()
    ths.fetch_ths_industry_fund_flow(page_size=10, fetch_page=lambda p: fetched.append(p) or {"rows": [{"industry_name": "x", "net_amount": 1.0}], "total_pages": 1})
    assert fetched == [1]  # 总页 1 → 不多拉


# ─────────────── hyzjl HTTP 层:GBK 解码链/单位命门/token ───────────────
_HYZJL_HTML = """<html><body>
<table class="m-table J-ajax-table">
<thead><tr><th>序号</th><th>行业</th><th>行业指数</th><th>涨跌幅</th><th>流入资金(亿)</th><th>流出资金(亿)</th><th>净额(亿)</th><th>公司家数</th><th>领涨股</th><th>涨跌幅</th><th>当前价(元)</th></tr></thead>
<tbody>
<tr><td>1</td><td><a href="http://q.10jqka.com.cn/thshy/detail/code/881157/">医疗服务</a></td><td>881157</td><td>5.51%</td><td>45.23</td><td>29.19</td><td>16.04</td><td>118</td><td><a>万邦医药</a></td><td>10.00%</td><td>52.30</td></tr>
<tr><td>2</td><td><a>半导体</a></td><td>881121</td><td>-1.20%</td><td>30.00</td><td>38.50</td><td>-8.50</td><td>160</td><td><a>中芯国际</a></td><td>2.10%</td><td>88.00</td></tr>
</tbody></table>
<span class="page_info">1/2</span>
</body></html>"""


def test_hyzjl_fetch_page_decodes_gbk_gzip_and_converts_yi_units(monkeypatch):
    import gzip as _gzip

    cap: dict = {}

    class FakeHttp:
        def get_bytes(self, url, *, headers=None, timeout=None, retries=0):
            cap["url"] = url
            cap["headers"] = headers
            return _gzip.compress(_HYZJL_HTML.encode("gb18030"))  # 真解码链:gzip+GBK

    monkeypatch.setattr(ths, "get_shared_http_client", lambda: FakeHttp())
    monkeypatch.setattr(ths, "_hexin_v_token", lambda: "T" * 60)
    out = ths._fetch_page_rows(1)
    assert cap["url"] == "https://data.10jqka.com.cn/funds/hyzjl/field/tradezdf/order/desc/page/1/ajax/1/free/1/"
    assert cap["headers"]["hexin-v"] == "T" * 60 and cap["headers"]["Cookie"] == "v=" + "T" * 60
    assert cap["headers"]["X-Requested-With"] == "XMLHttpRequest"
    assert cap["headers"]["Referer"] == "https://data.10jqka.com.cn/funds/hyzjl/"
    assert out["total_pages"] == 2  # span.page_info "1/2"
    rows = out["rows"]
    assert len(rows) == 2  # thead 被跳(探针「51」含表头的由来)
    first = rows[0]
    assert first["industry_name"] == "医疗服务" and first["pct_chg"] == 5.51
    assert first["net_amount"] == pytest.approx(1.604e9)  # ★单位命门:16.04亿 → 1.604e9
    assert first["inflow"] == pytest.approx(45.23e8) and first["outflow"] == pytest.approx(29.19e8)
    assert first["leader_name"] == "万邦医药" and first["leader_pct_chg"] == 10.0
    assert rows[1]["net_amount"] == pytest.approx(-8.5e8)  # 负净额同换算


def test_hexin_v_token_failure_is_typed_and_degrades(monkeypatch):
    monkeypatch.setenv("THS_NODE_BIN", "/nonexistent/node-binary")
    with pytest.raises(ths.ThsIndustryFundFlowError, match="hexin-v generation failed"):
        ths._hexin_v_token()  # 软依赖:无 node → typed error → 链层自动降 stockstar/cache


def test_hexin_v_token_via_real_node_when_available():
    import shutil

    if shutil.which("node") is None:
        pytest.skip("node not installed (soft dependency)")
    token = ths._hexin_v_token()
    assert len(token) == 60  # 探针/本机复核:v() 恒 60 位
