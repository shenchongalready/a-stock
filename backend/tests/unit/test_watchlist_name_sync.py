"""WATCHLIST-NAME-SYNC(2026-07-15):POSITION_SYNC 建行名字丢失修复。

① 写口治本:_held_positions 带出 account_positions.stock_name → 池外建行写名,
   缺 → get_stock_name 回退(回退失败不挡建行)。
② 读侧韧性:list_watchlist LEFT JOIN stock_metadata,COALESCE(NULLIF(w.stock_name,''),
   m.name, w.ts_code) 治所有存量空名行(对齐 alert_rule queue.py 同形)。无真库;
   ②的 SQL 语义用内存 sqlite 跑真生成的 SQL 验证(NULLIF/COALESCE/JOIN/别名列覆盖)。
"""
from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text

import src.services.ops.watchlist_service as wl
import src.services.watchlist_stage_service as svc

pytestmark = pytest.mark.unit


# ─────────────── ① 写口:持仓名带出 + 建行落名 ───────────────
def test_held_positions_sql_carries_stock_name(monkeypatch):
    cap: list = []
    monkeypatch.setattr(svc, "fetch_all", lambda sql, params: cap.append((sql, params)) or [])
    svc._held_positions(7)
    sql, params = cap[0]
    assert "MAX(NULLIF(stock_name, ''))" in sql  # 空串归 NULL、跨账户多行取非空名
    assert "GROUP BY user_id, ts_code" in sql  # 保持每 (user_id, ts_code) 一行(原 DISTINCT 语义)
    assert params == {"user_id": 7}


def test_sync_passes_position_name_to_bypass_row(monkeypatch):
    bypass: list = []

    def fake_fetch_all(sql, params):
        if "account_positions" in sql:
            return [{"user_id": 7, "ts_code": "300750.SZ", "stock_name": "宁德时代"}]
        return []

    monkeypatch.setattr(svc, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(svc, "advance_watchlist_stage", lambda uid, code, target: {"skipped": True, "reason": "not_in_pool"})
    monkeypatch.setattr(svc, "_create_bypass_holding_row", lambda uid, code, stock_name=None: bypass.append((uid, code, stock_name)))
    monkeypatch.setattr(svc, "_match_fill_anchor", lambda uid, code: None)
    out = svc.sync_stages_from_positions(user_id=7)
    assert out["created_bypass"] == 1
    assert bypass == [(7, "300750.SZ", "宁德时代")]  # 持仓名随建行传递


def test_bypass_row_named_skips_fallback(monkeypatch):
    cap: list = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: cap.append((sql, params)))
    monkeypatch.setattr(svc, "get_stock_name", lambda code: pytest.fail("有持仓名不应查 metadata"))
    svc._create_bypass_holding_row(7, "300750.SZ", stock_name="宁德时代")
    sql, params = cap[0]
    assert ":stock_name" in sql and params["stock_name"] == "宁德时代"


@pytest.mark.parametrize("missing_name", [None, "", "  "], ids=["NULL", "empty", "blank"])
def test_bypass_row_unnamed_falls_back_to_metadata(monkeypatch, missing_name):
    # 存量实况(2026-07-15 增补):空名存值是 NULL 非 ''——fallback 判据必须 NULL/''/空白同覆盖
    cap: list = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: cap.append((sql, params)))
    monkeypatch.setattr(svc, "get_stock_name", lambda code: "贵州茅台")
    svc._create_bypass_holding_row(7, "600519.SH", stock_name=missing_name)
    assert cap[0][1]["stock_name"] == "贵州茅台"


def test_bypass_row_fallback_failure_does_not_block_insert(monkeypatch):
    cap: list = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: cap.append((sql, params)))
    monkeypatch.setattr(svc, "get_stock_name", lambda code: (_ for _ in ()).throw(RuntimeError("metadata down")))
    svc._create_bypass_holding_row(7, "600519.SH", stock_name=None)  # 不上抛
    assert cap and cap[0][1]["stock_name"] is None  # 建行主链不被名字解析打挂,名留 NULL 由读侧兜


# ─────────────── ② 读侧:list re-resolve SQL 形 ───────────────
def test_list_watchlist_sql_resolves_empty_names(monkeypatch):
    cap: list = []
    monkeypatch.setattr(wl, "fetch_all", lambda sql, params: cap.append((sql, params)) or [])
    wl.list_watchlist(user_id=7)
    sql, _ = cap[0]
    assert "COALESCE(NULLIF(w.stock_name, ''), m.name, w.ts_code) AS stock_name" in sql
    assert "LEFT JOIN stock_metadata m ON m.ts_code = w.ts_code" in sql
    assert "w.status = 'ACTIVE'" in sql  # stock_metadata 亦有 status 列,必须限定前缀防歧义
    assert "ORDER BY w.updated_at DESC, w.id DESC" in sql


def test_list_watchlist_sql_semantics_on_sqlite(monkeypatch):
    """真生成的 SQL 在内存 sqlite 跑通语义:NULL→metadata 名(★存量实况形状·空名存值是
    NULL 非 '');''→metadata 名;NULL 且无 metadata→ts_code;有名保留。"""
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text(
            "CREATE TABLE watchlist (id INTEGER PRIMARY KEY, user_id INTEGER, ts_code TEXT,"
            " stock_name TEXT, status TEXT, updated_at TEXT)"
        ))
        c.execute(text("CREATE TABLE stock_metadata (ts_code TEXT, name TEXT, status TEXT)"))
        c.execute(text(
            "INSERT INTO watchlist VALUES"
            " (1, 7, '300750.SZ', '',   'ACTIVE', '2026-07-15'),"   # 空串名 + metadata 有名
            " (2, 7, '833333.BJ', NULL, 'ACTIVE', '2026-07-15'),"   # NULL 名 + metadata 无行
            " (3, 7, '600519.SH', '贵州茅台', 'ACTIVE', '2026-07-15'),"  # 已有名
            " (4, 7, '601127.SH', NULL, 'ACTIVE', '2026-07-15')"    # NULL 名 + metadata 有名(存量 id46/72 形状)
        ))
        c.execute(text("INSERT INTO stock_metadata VALUES ('300750.SZ', '宁德时代', 'L')"))
        c.execute(text("INSERT INTO stock_metadata VALUES ('601127.SH', '赛力斯', 'L')"))

    def sqlite_fetch_all(sql, params):
        with eng.connect() as c:
            return [dict(r) for r in c.execute(text(sql), params).mappings().all()]

    monkeypatch.setattr(wl, "fetch_all", sqlite_fetch_all)
    rows = wl.list_watchlist(user_id=7)
    names = {r["ts_code"]: r["stock_name"] for r in rows}
    assert names["601127.SH"] == "赛力斯"  # ★NULL 名 re-resolve → metadata 名(存量实况主形)
    assert names["300750.SZ"] == "宁德时代"  # NULLIF 把 '' 归 NULL → metadata 名生效
    assert names["833333.BJ"] == "833333.BJ"  # 双缺 → ts_code 兜底恒非空
    assert names["600519.SH"] == "贵州茅台"  # 有名行不被覆盖
