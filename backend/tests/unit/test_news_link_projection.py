"""NEWS-LINK-CONFIDENCE-PROJECT-001 · 三缺口路径 matched_stocks 投影(FE-7 行级强度档)。

不变式:凡 news 有 stock links,任何 /news 路径都投 matched_stocks。
覆盖:match_method 路径(承重·show all links·过滤只 gate news)/ theme 路径 / 空表
fallback 路径(typed 实体丢列须补回)/ 钉一恒数组(无链 []·非 null 非缺字段)/
钉二禁 N+1(聚合子查询在单 SQL 内·非应用层 per-row 查 links)/ 主路径回归不变。
"""
from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

import src.services.news.news_theme_service as nts
import src.services.news.query as q
from src.services.news.news_relation_service import MATCHED_STOCKS_SUBQUERY

pytestmark = pytest.mark.unit

_LINKS = [
    {"ts_code": "300308.SZ", "name": "中际旭创", "relation_type": "mentioned", "match_method": "targeted_fetch", "confidence": 0.92},
    {"ts_code": "000001.SZ", "name": "平安银行", "relation_type": "mentioned", "match_method": "text_name", "confidence": 0.85},
]


def _passthrough(monkeypatch):
    monkeypatch.setattr(q, "attach_visible_evidence_refs", lambda rows: rows)
    monkeypatch.setattr(q, "_attach_keyword_rule_inference", lambda rows: rows)
    monkeypatch.setattr(q, "enrich_news_theme_fields", lambda rows: rows, raising=False)


# ─────────────── 共享子查询片段(钉一 + 钉二 + show-all 的机制真相) ───────────────

def test_subquery_fragment_shape():
    assert "jsonb_agg" in MATCHED_STOCKS_SUBQUERY and "jsonb_build_object" in MATCHED_STOCKS_SUBQUERY
    assert "'[]'::jsonb" in MATCHED_STOCKS_SUBQUERY  # 钉一:恒数组(无链 news COALESCE 兜 [])
    assert "match_method', l.match_method" in MATCHED_STOCKS_SUBQUERY  # 投影含 match_method 键
    assert "'confidence', l.confidence" in MATCHED_STOCKS_SUBQUERY  # FE-7 强度档核心
    # show all links:子查询自身无 match_method 过滤(WHERE 只按 news_id 关联)
    where_part = MATCHED_STOCKS_SUBQUERY[MATCHED_STOCKS_SUBQUERY.index("WHERE") :]
    assert "match_method =" not in where_part and ":match_method" not in where_part


# ─────────────── match_method 路径(承重·FE-7 定向小节) ───────────────

def _wire_match_method(monkeypatch, rows):
    captured: dict = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return rows

    monkeypatch.setattr(q, "fetch_all", fake_fetch_all)
    _passthrough(monkeypatch)
    return captured


def test_match_method_path_projects_all_links(monkeypatch):
    captured = _wire_match_method(monkeypatch, [{"id": 1, "title": "t", "matched_stocks": list(_LINKS)}])
    out = q.list_news(match_method="targeted_fetch", ts_code="300308.SZ")
    sql = captured["sql"]
    assert "jsonb_agg" in sql and "'[]'::jsonb" in sql  # 投影走聚合子查询(钉二:单 SQL·无 per-row 查)
    assert "sl.match_method = :match_method" in sql  # match_method 保留作 news 门(EXISTS)
    # show all links:输出列全部链(targeted_fetch + text_name 都在·不按 match_method 裁剪)
    assert out[0]["matched_stocks"] == _LINKS
    assert {link["match_method"] for link in out[0]["matched_stocks"]} == {"targeted_fetch", "text_name"}


def test_match_method_path_no_links_empty_array(monkeypatch):
    _wire_match_method(monkeypatch, [{"id": 1, "title": "t", "matched_stocks": None}])
    out = q.list_news(match_method="targeted_fetch")
    assert out[0]["matched_stocks"] == []  # 钉一:恒数组·非 null 非缺字段


# ─────────────── 空表 fallback 路径(typed 实体丢列须补回) ───────────────

def test_fallback_path_reattaches_after_typed_entity(monkeypatch):
    row = {"id": 7, "title": "t", "matched_stocks": list(_LINKS)}
    captured: dict = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        return [row]

    monkeypatch.setattr(q, "fetch_all", fake_fetch_all)
    _passthrough(monkeypatch)
    # 模拟 typed 实体只保固定字段(to_dict 丢 matched_stocks)——补回逻辑必须真起作用
    monkeypatch.setattr(
        q.NewsArticle, "from_row",
        staticmethod(lambda r: SimpleNamespace(to_dict=lambda: {"id": r["id"], "title": r["title"]})),
    )
    monkeypatch.setattr(q, "_compatible_postgres_news_row", lambda item: dict(item))
    monkeypatch.setattr(q, "_normalize_market_signal_display", lambda item: item)
    # 走 fallback:让 stock-links 快速路径不可用
    import src.services.news.news_relation_service as nrs

    monkeypatch.setattr(nrs, "news_stock_links_ready", lambda: False)
    out = q.list_news(ts_code="300308.SZ")
    assert "jsonb_agg" in captured["sql"] and "EXISTS (SELECT 1 FROM news_stock_links sl" in captured["sql"]
    assert out[0]["matched_stocks"] == _LINKS  # 补回成功(不被 to_dict 吞)
    # 无链行 → [](钉一)
    row["matched_stocks"] = None
    out2 = q.list_news(ts_code="300308.SZ")
    assert out2[0]["matched_stocks"] == []


# ─────────────── theme 路径 ───────────────

def test_theme_path_projects_matched_stocks(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(nts, "fetch_one", lambda sql, params: {"id": 5})

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        return [{"id": 9, "title": "t", "matched_stocks": list(_LINKS)}, {"id": 10, "title": "u", "matched_stocks": None}]

    monkeypatch.setattr(nts, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(nts, "enrich_news_theme_fields", lambda rows: rows)
    out = nts.list_news_by_theme(theme_slug="ai")
    assert "jsonb_agg" in captured["sql"] and "'[]'::jsonb" in captured["sql"]
    assert out[0]["matched_stocks"] == _LINKS
    assert out[1]["matched_stocks"] == []  # 钉一:恒数组


# ─────────────── 不变式 + 回归 + 禁 N+1(结构断言) ───────────────

def _loops_contain_query_calls(func) -> bool:
    """AST 级钉二检查:函数内任何 for/while 循环体里出现 fetch_* 调用 = per-row N+1。"""
    import ast
    import textwrap

    tree = ast.parse(textwrap.dedent(inspect.getsource(func)))
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.While)):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Call):
                    name = getattr(inner.func, "id", getattr(inner.func, "attr", ""))
                    if str(name).startswith("fetch_"):
                        return True
    return False


def test_invariant_all_paths_use_shared_fragment_no_per_row_loop():
    # 三缺口路径共用单一真相片段(import MATCHED_STOCKS_SUBQUERY),主路径 jsonb_agg 原样
    q_src = inspect.getsource(q.list_news)
    assert q_src.count("MATCHED_STOCKS_SUBQUERY") >= 3  # match_method 分支 + fallback(import+use)
    assert "MATCHED_STOCKS_SUBQUERY" in inspect.getsource(nts.list_news_by_theme)
    # 钉二·禁 N+1:循环体内零 fetch_* 调用(聚合在单 SQL 内·非应用层 per-row 查 links)
    assert not _loops_contain_query_calls(q.list_news)
    assert not _loops_contain_query_calls(nts.list_news_by_theme)
    # 主路径(K45-F3 后):也切共享片段(全链投影·不再 in-join 聚合只投查询码)+ or [] 兜底
    import src.services.news.news_relation_service as nrs

    main_src = inspect.getsource(nrs.list_news_by_stock_links)
    assert "MATCHED_STOCKS_SUBQUERY" in main_src and 'item.get("matched_stocks") or []' in main_src
    assert not _loops_contain_query_calls(nrs.list_news_by_stock_links)