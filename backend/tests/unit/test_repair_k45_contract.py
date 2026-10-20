"""K45 契约修复车(K45-F2/F3/F4·2026-07-10·前端在等)。
F2 theme×match_method 组合显式 400(原静默吞参);F3 holdings/ts_code 路径 matched_stocks
直用 SQL 全链投影(K-5 五键·删恒空覆盖);F4 channels 恒记不变式跨写口(A-1 升档并集+
新插 bootstrap·replace_links 重建前并集回填);收尾 P-15 name COALESCE(五键值全非空)。"""
from __future__ import annotations

import inspect
import json
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_FIVE_KEYS = {"ts_code", "name", "relation_type", "match_method", "confidence"}


# ─────────────── K45-F2:组合传参 400 ───────────────


def test_f2_theme_with_match_method_raises():
    from src.services.news.query import list_news

    with pytest.raises(ValueError, match="组合"):
        list_news(theme="solid-state", match_method="targeted_fetch")  # 原:静默丢 match_method


def test_f2_route_converts_to_400():
    from fastapi import HTTPException

    import src.api.news_event_routes as routes

    with pytest.raises(HTTPException) as exc_info:
        routes.list_news_api(
            limit=50, source=None, sentiment=None, impact_level=None,
            ts_code=None, news_type=None, theme="solid-state", match_method="targeted_fetch",
        )
    assert exc_info.value.status_code == 400  # HTTP shape:组合 400(契约 {"detail":...})


# ─────────────── K45-F3:matched_stocks 直用 SQL 投影(K-5 五键·全链) ───────────────

_SQL_ROW = {
    "id": 9, "legacy_news_id": None, "title": "T", "published_at": "2026-07-09",
    "matched_ts_codes": ["000001.SZ", "600519.SH"],
    "matched_stocks": [
        {"ts_code": "000001.SZ", "name": "平安银行", "relation_type": "mentioned",
         "match_method": "related_ts_codes", "confidence": 0.9},
        {"ts_code": "600519.SH", "name": "贵州茅台", "relation_type": "mentioned",
         "match_method": "targeted_fetch", "confidence": 0.95},
    ],
}


def test_f3_holdings_uses_sql_projection_five_keys(monkeypatch):
    import src.services.news.news_relation_service as nrs
    import src.services.news.query as q

    monkeypatch.setattr(nrs, "list_news_by_stock_links", lambda codes, **kw: [dict(_SQL_ROW)])
    out = q.list_holding_related_news(ts_codes=["000001.SZ"], limit=10)
    news = out["news"][0]
    # 原覆盖逻辑按不存在的 item["ts_code"] 重建 → 恒空+三键;现直用 SQL 投影
    assert news["matched_ts_codes"] == ["000001.SZ", "600519.SH"]  # 全链·非恒空
    assert len(news["matched_stocks"]) == 2
    assert all(set(stock) == _FIVE_KEYS for stock in news["matched_stocks"])  # K-5 五键·非三键
    assert "industry" not in news["matched_stocks"][0]  # 旧三键 shape 死法


def test_f3_holdings_no_links_stays_empty_array(monkeypatch):
    import src.services.news.news_relation_service as nrs
    import src.services.news.query as q

    row = {**_SQL_ROW, "matched_ts_codes": None, "matched_stocks": None}
    monkeypatch.setattr(nrs, "list_news_by_stock_links", lambda codes, **kw: [row])
    news = q.list_holding_related_news(ts_codes=["000001.SZ"], limit=10)["news"][0]
    assert news["matched_ts_codes"] == [] and news["matched_stocks"] == []  # 恒数组(钉一)


def test_f3_ts_code_path_projects_all_links_not_only_queried(monkeypatch):
    import src.services.news.news_relation_service as nrs

    captured: dict[str, Any] = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"], captured["params"] = sql, params
        return []

    monkeypatch.setattr(nrs, "fetch_all", fake_fetch_all)
    nrs.list_news_by_stock_links(["600519.SH"], limit=10)
    sql = captured["sql"]
    # 全链投影=相关子查询(不按查询码裁剪·P-15/17 病灶:JOIN 行内聚合只投当前股 34/100)
    assert "WHERE l2.news_id = a.id" in sql  # matched_ts_codes 子查询列全链
    assert sql.count("SELECT jsonb_agg(") == 1 and "'[]'::jsonb" in sql  # matched_stocks=共享片段(恒数组·子查询遮蔽外层 l=聚合全链)
    assert "GROUP BY a.id" in sql and ") AS matched_stocks" in sql
    assert "MAX(l.confidence) AS max_link_confidence" in sql  # 排序权重仍按查询码的链(门语义保留)
    assert captured["params"]["ts_codes"] == ["600519.SH"]


# ─────────────── K45-F4:channels 恒记不变式跨写口 ───────────────


class _CaptureSession:
    def __init__(self, select_rows=None):
        self.calls: list[tuple[str, dict]] = []
        self._select_rows = select_rows or []

    def execute(self, sql, params=None):
        self.calls.append((str(sql), params or {}))
        rows = self._select_rows if str(sql).lstrip().startswith("SELECT") else []
        outer = self

        class _R:
            def mappings(self):
                return iter(rows)

            def scalar_one_or_none(self):
                return None

        return _R()


def test_f4_a1_upgrade_unions_channels_and_bootstraps_insert():
    import src.services.news.news_entity_linking_service as nel

    session = _CaptureSession()
    nel.upsert_links_no_downgrade(
        session,
        news_id=9,
        links=[{"ts_code": "600519.SH", "match_method": "name_dictionary", "confidence": 0.85,
                "matched_text": "贵州茅台", "metadata": {"hit_field": "title"}}],
        source="a1_name_backfill",
    )
    sql, params = session.calls[0]
    # 升档不再 metadata 整覆盖:旧 channels(或旧 match_method bootstrap)∪ 新通道
    assert "jsonb_array_elements_text" in sql
    assert "news_stock_links.metadata->'channels'" in sql and "EXCLUDED.metadata->'channels'" in sql
    assert "to_jsonb(ARRAY[news_stock_links.match_method])" in sql  # 旧行无键 bootstrap
    # 新插行 channels 以本通道 bootstrap(P-16:覆盖率 0.0285% 病灶)
    meta = json.loads(params["metadata"])
    assert meta["channels"] == ["name_dictionary"] and meta["hit_field"] == "title"


def test_f4_replace_links_merges_prior_channels(monkeypatch):
    import src.services.news.news_pg_writer_service as pw

    old_rows = [
        {"ts_code": "600519.SH", "match_method": "targeted_fetch",
         "metadata": {"channels": ["targeted_fetch"]}},
        {"ts_code": "000001.SZ", "match_method": "related_ts_codes", "metadata": {}},  # 无键→bootstrap
    ]
    session = _CaptureSession(select_rows=old_rows)
    monkeypatch.setattr(
        pw,
        "_extract_stock_codes",
        lambda row, s2c, matcher, nd: [
            {"ts_code": "600519.SH", "match_method": "related_ts_codes", "confidence": 0.9,
             "matched_text": "600519", "metadata": {}},
        ],
    )
    pw.replace_links(session, news_id=9, row={"id": 1, "source": "cls"}, symbol_to_code={}, code_to_name={})
    insert_calls = [(s, p) for s, p in session.calls if "INSERT INTO news_stock_links" in s]
    assert len(insert_calls) == 1
    meta = json.loads(insert_calls[0][1]["metadata"])
    # revision 重建不再灭 channels:旧 ∪ 新通道(去重保序)
    assert meta["channels"] == ["targeted_fetch", "related_ts_codes"]
    # 先读后删(顺序不变式:SELECT 在 DELETE 前)
    kinds = [s.split()[0] for s, _ in session.calls[:2]]
    assert kinds[0] == "SELECT" and kinds[1] == "DELETE"


def test_f4_replace_links_new_link_bootstraps_channel(monkeypatch):
    import src.services.news.news_pg_writer_service as pw

    session = _CaptureSession(select_rows=[])  # 首写:无旧行
    monkeypatch.setattr(
        pw,
        "_extract_stock_codes",
        lambda row, s2c, matcher, nd: [
            {"ts_code": "300750.SZ", "match_method": "related_ts_codes", "confidence": 0.9,
             "matched_text": "300750", "metadata": {}},
        ],
    )
    pw.replace_links(session, news_id=9, row={"id": 1, "source": "cls"}, symbol_to_code={}, code_to_name={})
    insert_calls = [(s, p) for s, p in session.calls if "INSERT INTO news_stock_links" in s]
    meta = json.loads(insert_calls[0][1]["metadata"])
    assert meta["channels"] == ["related_ts_codes"]  # 首写即有 channels(不再只 targeted 写口有)


# ─────────────── K45 收尾:P-15 name COALESCE(五键值全非空) ───────────────


def test_name_projection_coalesce_never_null():
    from src.services.news.news_relation_service import MATCHED_STOCKS_SUBQUERY

    # P-15 裁定:name 三级兜底——link.stock_name 优先 → stock_metadata 名 → ETF 等无元数据
    # 行回退 ts_code(不臆造·五键值全非空;真库 197/197 全绿归 Codex P-15 复跑)
    assert "COALESCE(l.stock_name, sm.name, l.ts_code)" in MATCHED_STOCKS_SUBQUERY
    assert "LEFT JOIN stock_metadata sm ON sm.ts_code = l.ts_code" in MATCHED_STOCKS_SUBQUERY
    assert "'name', l.stock_name," not in MATCHED_STOCKS_SUBQUERY  # 裸投影(可 null)死法


def test_name_projection_main_list_same_coalesce(monkeypatch):
    # 主列表 name 同口径三级兜底——全 matched_stocks 路径统一·不留裸投影。
    # 沿革:原断言内联 agg 形(sl 别名·LEFT JOIN+FILTER);B-P1-1(2026-07-16)主列表改
    # 先选页再聚合·matched_stocks 直接复用 MATCHED_STOCKS_SUBQUERY(形状单一真相·l 别名·
    # 片段内容三级兜底由 test_name_projection_coalesce_never_null 锁)→ 断言改为片段在场。
    import src.services.news.news_relation_service as nrs

    captured: dict = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"] = sql
        return []

    monkeypatch.setattr(nrs, "fetch_all", fake_fetch_all)
    nrs.list_news_articles(limit=10)
    sql = captured["sql"]
    assert nrs.MATCHED_STOCKS_SUBQUERY in sql  # 共享片段在场=三级兜底同口径
    assert "'name', sl.stock_name," not in sql and "'name', l.stock_name," not in sql  # 裸投影(可 null)死法
