"""VALUATION-CHUNK-PRUNING(2026-07-16):估值查询规划开销——①无 trade_date 下界=规划器
逐 chunk 评估 1304 个(1.61s 规划/99ms 执行)→ 应用层算字面日期参(★禁 SQL 内
CURRENT_DATE - interval:常量折叠不进 chunk 排除);窄窗不足回退无界=结果严格等价;
②同文件四 list_* 同修;③percentile 短缓存共享(risk-score 与端点不重复扫)。无真库。"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, text

import src.repositories.timescale_historical_market_mixin as mixin_mod
from src.repositories.timescale_historical_market_mixin import TimescaleHistoricalMarketMixin

pytestmark = pytest.mark.unit


class _Store(TimescaleHistoricalMarketMixin):
    pass


# ─────────────── ① SQL 形:字面日期参·禁 CURRENT_DATE ───────────────
def test_bounded_sql_carries_literal_start_date_param(monkeypatch):
    captured: list[tuple[str, dict]] = []
    monkeypatch.setattr(mixin_mod, "fetch_all", lambda sql, params: captured.append((sql, params)) or [{"x": i} for i in range(30)])
    _Store().list_daily_basic(ts_code="600519.sh", limit=30)
    sql, params = captured[0]
    assert "trade_date >= :start_date" in sql  # chunk 排除下界
    assert isinstance(params["start_date"], date)  # ★应用层字面日期参
    assert "CURRENT_DATE" not in sql  # ★禁 SQL 内算(常量折叠不进 chunk 排除·仍 1.08s)
    assert params["ts_code"] == "600519.SH"
    assert len(captured) == 1  # 行数足=单查零回退


def test_all_four_recent_list_queries_bounded(monkeypatch):
    captured: list[str] = []
    monkeypatch.setattr(mixin_mod, "fetch_all", lambda sql, params: captured.append(sql) or [{"x": i} for i in range(30)])
    store = _Store()
    store.list_daily_quotes(ts_code="600519.SH", limit=30)
    store.list_index_daily(ts_code="000001.SH", limit=30)
    store.list_daily_basic(ts_code="600519.SH", limit=30)
    store.list_adj_factors(ts_code="600519.SH", limit=30)
    assert len(captured) == 4 and all("trade_date >= :start_date" in sql for sql in captured)  # ② 同型全加


def test_window_scales_with_limit():
    store = _Store()
    small = store._recent_start_date(30)
    large = store._recent_start_date(1095)
    assert (date.today() - small).days == 30 * 2 + 60  # 2×limit+60(交易日率+节假日+停牌缓冲)
    assert large < small  # 大 limit(估值 3 年窗)窗口更远·不截数据


def test_falls_back_to_unbounded_when_rows_short(monkeypatch):
    calls: list[str] = []

    def fake_fetch(sql, params):
        calls.append(sql)
        if ":start_date" in sql:
            return [{"x": 1}]  # 窄窗只有 1 行(新股/超长停牌)
        return [{"x": i} for i in range(5)]  # 无界=全量 5 行

    monkeypatch.setattr(mixin_mod, "fetch_all", fake_fetch)
    rows = _Store().list_adj_factors(ts_code="600519.SH", limit=30)
    assert len(calls) == 2 and ":start_date" not in calls[1]  # 回退无界(等价保证)
    assert len(rows) == 5  # 结果=无界结果


# ─────────────── 等价对拍(sqlite 真跑生成的两形 SQL) ───────────────
def test_equivalence_pairwise_on_sqlite(monkeypatch):
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE ts_adj_factors (ts_code TEXT, trade_date DATE, adj_factor REAL)"))
        for i in range(40):  # 活跃股:近 40 天连续行
            c.execute(text("INSERT INTO ts_adj_factors VALUES ('600519.SH', :d, 1.1)"),
                      {"d": (date.today() - timedelta(days=i)).isoformat()})
        for i in range(5):  # 停牌股:行全在窗外(400+ 天前)
            c.execute(text("INSERT INTO ts_adj_factors VALUES ('000002.SZ', :d, 1.0)"),
                      {"d": (date.today() - timedelta(days=400 + i)).isoformat()})

    def sqlite_fetch_all(sql, params):
        with eng.connect() as c:
            return [dict(r) for r in c.execute(text(sql), params).mappings().all()]

    monkeypatch.setattr(mixin_mod, "fetch_all", sqlite_fetch_all)
    store = _Store()
    active = store.list_adj_factors(ts_code="600519.SH", limit=30)
    assert len(active) == 30  # 活跃股窄窗即足(与修前 30 行等价)
    suspended = store.list_adj_factors(ts_code="000002.SZ", limit=30)
    assert len(suspended) == 5  # ★停牌股经回退拿到全部行=修前无界结果(不丢行)
    assert str(suspended[0]["trade_date"])[:10] == (date.today() - timedelta(days=400)).isoformat()


# ─────────────── ③ percentile 短缓存共享 ───────────────
def test_valuation_percentile_shares_cached_base(monkeypatch):
    import src.infrastructure.cache as cache
    import src.services.stock.analytics_service as svc

    store: dict = {}
    calls = {"produced": 0}

    def fake_gosj(key, producer, *, ttl_seconds):
        store.setdefault("key", key)
        store["ttl"] = ttl_seconds
        if key not in store.setdefault("values", {}):
            calls["produced"] += 1
            store["values"][key] = producer()
        return store["values"][key]

    monkeypatch.setattr(cache, "get_or_set_json", fake_gosj)
    monkeypatch.setattr(svc, "list_daily_basic", lambda ts, limit: [{"trade_date": "2026-07-15", "pe_ttm": 10.0, "pb": 1.0, "ps_ttm": 2.0, "dv_ttm": 3.0}])
    first = svc.analyze_valuation_percentile("600519.SH")
    second = svc.analyze_valuation_percentile("600519.SH")  # risk-score 内部同调=共享
    assert calls["produced"] == 1  # ★基础结果只算一遍
    assert first == second and first["samples"] == 1  # 口径零变
    assert "valuation_percentile" in store["key"] and "600519.SH" in store["key"] and store["ttl"] == 120
