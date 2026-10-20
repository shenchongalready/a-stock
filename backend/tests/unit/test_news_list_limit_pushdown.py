"""B-P1-1(2026-07-16):新闻列表先聚合全表再 LIMIT——list_news_articles 原形对全表
LEFT JOIN×3 + GROUP BY 聚合 ~68.8 万 news 再排序取 12(首页 1.2-3.4s·72 调用累计 227s);
改为先按同过滤+同排序键选出 LIMIT 条 id(page CTE·MATERIALIZED)再仅对这页 LATERAL 聚合
(隔离库证 1-3ms)。等价门=语义锁死非性能门:①页选择与旧最终页严格同集合同顺序(过滤全
下推 page·排序键逐字同·id DESC 全序兜底);②无链条目恒空数组非 null;③matched_stocks
复用 MATCHED_STOCKS_SUBQUERY(形状单一真相·键列 NOT NULL 下与旧 FILTER 形语义等价)。
PG 聚合/LATERAL 语法 sqlite 跑不了→真库同参新旧对拍字节等归 Codex-DB 真库门;本文件锁
SQL 形与后处理等价(fixture 复刻有链/无链混合页)。无真库无网。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

import src.services.news.news_relation_service as nrs

pytestmark = pytest.mark.unit

# 旧形最终排序键(等价基准·逐字):页选择与输出顺序都必须用它
_ORDER_KEY = "COALESCE(a.published_at, a.created_at) DESC, a.id DESC"


def _capture_sql(monkeypatch, rows=None):
    captured: dict = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return rows or []

    monkeypatch.setattr(nrs, "fetch_all", fake_fetch_all)
    return captured


# ─────────────── ① SQL 形:先选页再聚合 ───────────────
def test_page_cte_limits_before_aggregation(monkeypatch):
    captured = _capture_sql(monkeypatch)
    nrs.list_news_articles(limit=12)
    sql = captured["sql"]
    assert sql.index("LIMIT :limit") < sql.index("JOIN page p ON p.id = a.id")  # ★LIMIT 在 page 内=先选 12 条 id
    assert "GROUP BY a.id" not in sql  # 全表 GROUP BY 聚合形死法
    assert sql.count("LEFT JOIN LATERAL") == 2  # 股票码/行业聚合只对页内行
    assert nrs.MATCHED_STOCKS_SUBQUERY in sql  # 共享片段(相关子查询·仅对返回行求值)
    assert captured["params"] == {"limit": 12}


def test_page_and_output_share_exact_order_key(monkeypatch):
    # 等价命门:页选择排序键 = 输出排序键 = 旧形最终排序键(id DESC 兜底=全序·无 tie 歧义)
    captured = _capture_sql(monkeypatch)
    nrs.list_news_articles(limit=12)
    assert captured["sql"].count(f"ORDER BY {_ORDER_KEY}") == 2  # page 内 + 外层各一次


def test_all_filters_pushed_into_page_cte(monkeypatch):
    # 过滤留在外层=选错 12 条(先选后滤丢行)——四过滤参必须全在 page 的 WHERE 里
    captured = _capture_sql(monkeypatch)
    nrs.list_news_articles(limit=12, source="cls", sentiment="positive", impact_level="high", news_type="stock")
    sql = captured["sql"]
    page_seg = sql.split("WITH page AS MATERIALIZED", 1)[1].split("LIMIT :limit", 1)[0]
    for cond in (
        "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'",
        "a.source = :source",
        "a.sentiment = :sentiment",
        "a.impact_level = :impact_level",
        "a.news_type = :news_type",
    ):
        assert cond in page_seg
    assert captured["params"]["source"] == "cls" and captured["params"]["news_type"] == "stock"


def test_empty_aggregates_coalesce_to_empty_arrays(monkeypatch):
    # 钉一恒数组:无链 news 的 matched_ts_codes/matched_industries 仍空数组非 null
    # (旧形 array_remove(array_agg(DISTINCT ...), NULL)={} ·新形 LATERAL 无行→NULL→COALESCE '{}')
    captured = _capture_sql(monkeypatch)
    nrs.list_news_articles(limit=12)
    sql = captured["sql"]
    assert "COALESCE(codes.matched_ts_codes, '{}')" in sql
    assert "COALESCE(inds.matched_industries, '{}')" in sql
    assert "'[]'::jsonb" in sql  # matched_stocks 恒数组(片段内 COALESCE)


# ─────────────── ② 后处理等价:有链/无链混合页 ───────────────
_TS = datetime(2026, 7, 16, 9, 0, tzinfo=timezone.utc)


def _row(pk, *, legacy=None, codes=None, industries=None, stocks=None):
    return {
        "id": pk,
        "legacy_news_id": legacy,
        "title": f"t{pk}",
        "summary": None,
        "content": None,
        "source": "cls",
        "url": None,
        "published_at": _TS,
        "sentiment": None,
        "impact_level": None,
        "credibility_score": None,
        "news_type": "stock",
        "source_type": None,
        "language": None,
        "country": None,
        "source_confidence": None,
        "source_status": "ACTIVE",
        "created_at": _TS,
        "updated_at": _TS,
        "matched_ts_codes": codes if codes is not None else [],
        "matched_industries": industries if industries is not None else [],
        "matched_stocks": stocks if stocks is not None else [],
    }


def test_mixed_page_postprocessing_identical_to_old(monkeypatch):
    linked_stock = {"ts_code": "600519.SH", "name": "贵州茅台", "relation_type": "mentioned", "match_method": "keyword", "confidence": 0.9}
    _capture_sql(
        monkeypatch,
        rows=[
            _row(101, legacy=9001, codes=["600519.SH"], industries=["白酒"], stocks=[linked_stock]),
            _row(102),  # 无链条目(空聚合)
        ],
    )
    out = nrs.list_news_articles(limit=12)
    assert [item["postgres_news_id"] for item in out] == [101, 102]  # 顺序=SQL 返回序·id 保真
    assert out[0]["id"] == 9001 and out[1]["id"] == 102  # legacy 优先·无 legacy 用原 id(旧逻辑零变)
    assert out[0]["matched_ts_codes"] == ["600519.SH"]
    assert out[0]["related_ts_codes"] == "600519.SH" and out[0]["related_industries"] == "白酒"
    assert out[0]["matched_stocks"] == [linked_stock]
    # ★空聚合条目:恒数组/恒空串——契约 shape 零变(前端无感)
    assert out[1]["matched_ts_codes"] == [] and out[1]["matched_stocks"] == []
    assert out[1]["related_ts_codes"] == "" and out[1]["related_industries"] == ""


def test_null_aggregates_from_driver_still_normalize(monkeypatch):
    # 驱动层若把空数组返成 None(极端形):后处理仍归一恒数组·不 raise
    _capture_sql(monkeypatch, rows=[_row(103, codes=None, industries=None, stocks=None) | {"matched_ts_codes": None, "matched_industries": None, "matched_stocks": None}])
    out = nrs.list_news_articles(limit=12)
    assert out[0]["matched_ts_codes"] == [] and out[0]["matched_stocks"] == []
    assert out[0]["related_ts_codes"] == "" and out[0]["related_industries"] == ""


# ─────────────── ③ 范围:别的 /news 路径零变 ───────────────
def test_stock_links_path_untouched(monkeypatch):
    # 派工③:只改 list_news_articles;list_news_by_stock_links(按股过滤·JOIN 门形)不动
    captured = _capture_sql(monkeypatch)
    nrs.list_news_by_stock_links(["600519.SH"], limit=10)
    sql = captured["sql"]
    assert "WITH ranked AS" in sql and "GROUP BY a.id" in sql  # 原形原样(行数受股过滤限·非全表聚合)
    assert "WITH page AS" not in sql
