"""A-3 定向新闻 · 目标集并集/provider 接线/targeted_fetch 0.92/洞二升级不降级/洞三钩子/节流/K-5。无真库无网。"""
from __future__ import annotations

import inspect
import json

import pytest

import src.services.news.targeted_news_service as tn

pytestmark = pytest.mark.unit


# ─────────────── 洞一:目标集=候选∪持仓 全体用户并集 distinct ───────────────
def test_targeted_universe_union_dedup(monkeypatch):
    cap: list = []
    monkeypatch.setattr(tn, "fetch_all", lambda sql, params: cap.append(sql) or [{"ts_code": "600519.SH"}, {"ts_code": "000001.SZ"}])
    codes = tn.targeted_universe()
    sql = cap[0]
    assert "SELECT DISTINCT ts_code" in sql and "UNION" in sql  # 并集去重
    assert "stage != 'ARCHIVED'" in sql and "quantity > 0" in sql  # 候选(非归档)∪持仓(ACTIVE)
    assert "user_id" not in sql  # 洞一:全体用户全局一份、严禁 per-user
    assert codes == ["600519.SH", "000001.SZ"]


# ─────────────── 洞二:一行 upsert·升级不降级·channels 痕迹 ───────────────
def test_upsert_targeted_link_merge_rule(monkeypatch):
    # A-3-FIX-2 通用合并规则(provenance 与 confidence 正交):无 WHERE 恒执行(channels 恒记)
    cap: list = []
    monkeypatch.setattr(tn, "execute", lambda sql, params: cap.append((sql, params)))
    tn.upsert_targeted_link(news_id=11, ts_code="600519.sh")
    sql, params = cap[0]
    assert "ON CONFLICT (news_id, ts_code, relation_type)" in sql
    assert "WHERE news_stock_links.confidence" not in sql  # 旧「conf< 才更新」已废(0.95 行恒吞 0.92=命门)
    assert "GREATEST(news_stock_links.confidence, EXCLUDED.confidence)" in sql  # confidence 取最高·不降
    assert params["match_method"] == "targeted_fetch" and params["confidence"] == 0.92
    assert params["ts_code"] == "600519.SH"


# ── 三场景(防复发·锁各自 SQL 机制;服务端语义级验证归 Codex——A-3-FIX mock 假绿教训) ──
def _upsert_sql(monkeypatch) -> tuple[str, dict]:
    cap: list = []
    monkeypatch.setattr(tn, "execute", lambda sql, params: cap.append((sql, params)))
    tn.upsert_targeted_link(news_id=11, ts_code="600519.SH")
    return cap[0]


def test_scenario_insert_fresh_link(monkeypatch):
    # 场景1:无既有链接 → INSERT targeted_fetch/0.92/channels=['targeted_fetch']
    sql, params = _upsert_sql(monkeypatch)
    assert params["match_method"] == "targeted_fetch" and params["confidence"] == 0.92
    assert json.loads(params["metadata"]) == {"channels": ["targeted_fetch"]}


def test_scenario_existing_higher_not_downgraded_but_channel_recorded(monkeypatch):
    # 场景2(命门·首跑挂这):既有 related_ts_codes 0.95 → conf 保 0.95(GREATEST)、canonical 保旧
    # (CASE: EXCLUDED 0.92 > 0.95 假 → ELSE 旧 match_method)、channels 仍并入 targeted_fetch(无 WHERE)
    sql, _ = _upsert_sql(monkeypatch)
    assert "CASE WHEN EXCLUDED.confidence > news_stock_links.confidence" in sql
    assert "ELSE news_stock_links.match_method END" in sql  # 没升级 → canonical 不动
    assert "EXCLUDED.match_method" in sql[sql.index("jsonb_build_object") :]  # 新通道仍进 channels


def test_scenario_existing_lower_upgraded(monkeypatch):
    # 场景3:既有 text_name 0.85 → GREATEST→0.92、CASE 真分支 → canonical=targeted_fetch、channels 并集
    sql, _ = _upsert_sql(monkeypatch)
    assert "THEN EXCLUDED.match_method" in sql  # 升级 → canonical 跟随最高档
    boot = "to_jsonb(ARRAY[news_stock_links.match_method])"
    assert boot in sql  # 旧 channels 缺 → bootstrap 自旧 match_method(text_name 进痕迹)


def test_channels_dedup_union(monkeypatch):
    # channels 去重并集:同通道重跑不产生重复元素(jsonb_agg DISTINCT over array_elements_text)
    sql, _ = _upsert_sql(monkeypatch)
    assert "jsonb_agg(DISTINCT channel)" in sql and "jsonb_array_elements_text" in sql


def test_upsert_targeted_link_no_bindparam_type_aliasing(monkeypatch):
    # A-3-FIX 结构断言(防复发·真库 gate 抓的洞):同一 :ts_code 喂 ts_code(VARCHAR)+matched_text(TEXT)
    # 两异型列 → psycopg 服务端类型推断 AmbiguousParameter(mock 测不做推断=假绿)。
    cap: list = []
    monkeypatch.setattr(tn, "execute", lambda sql, params: cap.append((sql, params)))
    tn.upsert_targeted_link(news_id=11, ts_code="600519.SH")
    sql, params = cap[0]
    values_clause = sql[sql.index("VALUES") : sql.index("ON CONFLICT")]
    assert values_clause.count(":ts_code") == 1  # :ts_code 仅喂 ts_code 列、不复用
    assert ":matched_text" in values_clause  # matched_text 列用独立 bindparam
    assert params["matched_text"] == "600519.SH" and params["ts_code"] == "600519.SH"  # 值同、参独立


# ─────────────── provider 接线 per-ts_code + 失败隔离 + dedup 复用 ───────────────
def test_sync_per_code_link_and_failure_isolation(monkeypatch):
    from src.services.news.models import NewsItem

    fetched_codes: list = []
    saved: list = []
    linked: list = []

    class _FakeProvider:
        def fetch(self, limit=20, *, ts_codes=None, **_):
            code = ts_codes[0]
            fetched_codes.append(code)
            if code == "000002.SZ":
                raise RuntimeError("em down")  # 单票失败
            return [NewsItem(title=f"news {code}", summary=None, content=None, source="eastmoney_stock", url=f"https://em/{code}", published_at=None)]

    import src.services.news.providers as providers_mod

    monkeypatch.setattr(providers_mod, "EastmoneyStockNewsProvider", _FakeProvider)
    import src.services.news.store as store_mod

    monkeypatch.setattr(store_mod, "save_news_item", lambda item, **kw: saved.append(item.title) or {"inserted": True, "news": {"id": len(saved)}})
    monkeypatch.setattr(tn, "upsert_targeted_link", lambda **kw: linked.append(kw))

    out = tn.sync_targeted_news(ts_codes=["600519.SH", "000002.SZ", "300750.SZ"])
    assert fetched_codes == ["600519.SH", "000002.SZ", "300750.SZ"]  # per-ts_code 逐票
    assert out["failed"] == 1 and out["linked"] == 2  # 失败隔离:单票挂跳过继续
    assert all(kw["ts_code"] in ("600519.SH", "300750.SZ") for kw in linked)  # 确定关联 per-code


def test_sync_dedup_hit_still_links(monkeypatch):
    # dedup 命中(同文已在库)→ 仍补 targeted 链接(幂等·洞二 upsert 保不降级)
    from src.services.news.models import NewsItem

    class _P:
        def fetch(self, limit=20, *, ts_codes=None, **_):
            return [NewsItem(title="dup", summary=None, content=None, source="eastmoney_stock", url="https://em/dup", published_at=None)]

    import src.services.news.providers as providers_mod
    import src.services.news.store as store_mod

    monkeypatch.setattr(providers_mod, "EastmoneyStockNewsProvider", _P)
    monkeypatch.setattr(store_mod, "save_news_item", lambda item, **kw: {"inserted": False, "reason": "url_hash_duplicate", "news": {"id": 99}})
    linked: list = []
    monkeypatch.setattr(tn, "upsert_targeted_link", lambda **kw: linked.append(kw))
    out = tn.sync_targeted_news(ts_codes=["600519.SH"])
    assert out["inserted"] == 0 and out["linked"] == 1 and linked[0]["news_id"] == 99


# ─────────────── ③ 节流:provider 经东财 Part B 入口 ───────────────
def test_provider_uses_em_throttled_client():
    from src.services.news.providers import EastmoneyStockNewsProvider

    src = inspect.getsource(EastmoneyStockNewsProvider._fetch_one)
    assert "eastmoney_get_bytes" in src  # 走 _em_throttle(≥1s) 入口
    fetch_src = inspect.getsource(EastmoneyStockNewsProvider.fetch)
    assert "time.sleep(0.3)" not in fetch_src  # 本地 sleep 已让位节流


# ─────────────── 洞三:入池钩子单票拉(best-effort·≤3 票) ───────────────
def test_batch_add_hook_triggers_targeted_fetch(monkeypatch):
    import src.services.ops.watchlist_service as wl

    monkeypatch.setattr(wl, "_pool_active_ts_codes", lambda **k: set())
    monkeypatch.setattr(wl, "_held_ts_codes", lambda uid: set())
    monkeypatch.setattr(wl, "_stock_name", lambda code: None)
    monkeypatch.setattr(wl, "execute", lambda sql, params: 1)  # 桩返 rowcount(BZ-4 后 0=冲突 skip)
    calls: list = []
    monkeypatch.setattr(tn, "sync_targeted_news", lambda ts_codes=None, **kw: calls.append(ts_codes) or {})
    out = wl.batch_add_watchlist_items(user_id=7, items=[{"ts_code": "600519.SH", "source": "SCREENER"}])
    assert out["created"] == 1 and out["created_codes"] == ["600519.SH"]
    assert calls == [["600519.SH"]]  # 入池成功 → 单票定向拉


def test_batch_add_hook_skips_large_batch_and_swallows_error(monkeypatch):
    import src.services.ops.watchlist_service as wl

    monkeypatch.setattr(wl, "_pool_active_ts_codes", lambda **k: set())
    monkeypatch.setattr(wl, "_held_ts_codes", lambda uid: set())
    monkeypatch.setattr(wl, "_stock_name", lambda code: None)
    monkeypatch.setattr(wl, "execute", lambda sql, params: 1)  # 桩返 rowcount(BZ-4 后 0=冲突 skip)
    calls: list = []
    monkeypatch.setattr(tn, "sync_targeted_news", lambda ts_codes=None, **kw: calls.append(ts_codes) or {})
    items = [{"ts_code": f"60051{i}.SH", "source": "SCREENER"} for i in range(5)]
    out = wl.batch_add_watchlist_items(user_id=7, items=items)
    assert out["created"] == 5 and not calls  # >3 票不同步拉(节流 ≥1s/票拖挂 API·盘后全量兜底)

    # 钩子失败不打挂入池
    monkeypatch.setattr(tn, "sync_targeted_news", lambda ts_codes=None, **kw: (_ for _ in ()).throw(RuntimeError("em down")))
    out2 = wl.batch_add_watchlist_items(user_id=7, items=[{"ts_code": "300750.SZ", "source": "EVENT"}])
    assert out2["created"] == 1  # best-effort


# ─────────────── K-5:list_news 加 match_method(守旧语义) ───────────────
def test_list_news_match_method_filter(monkeypatch):
    import src.services.news.query as query

    cap: list = []
    monkeypatch.setattr(query, "fetch_all", lambda sql, params: cap.append((sql, params)) or [])
    monkeypatch.setattr(query, "attach_visible_evidence_refs", lambda rows: rows)
    monkeypatch.setattr(query, "_attach_keyword_rule_inference", lambda rows: rows)
    query.list_news(match_method="targeted_fetch", ts_code="600519.SH")
    sql, params = cap[0]
    assert "sl.match_method = :match_method" in sql and params["match_method"] == "targeted_fetch"
    assert "sl.ts_code = :ts_code" in sql and params["ts_code"] == "600519.SH"


def test_list_news_without_match_method_keeps_old_paths():
    import src.services.news.query as query

    src = inspect.getsource(query.list_news)
    assert "if match_method and not theme:" in src  # 专用短路;不传 → 旧路径原样(守旧语义零破)
    sig = inspect.signature(query.list_news)
    assert sig.parameters["match_method"].default is None  # 加法参数·默认关