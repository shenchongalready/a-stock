"""EVIDENCE-REFS-UNION(2026-07-16):attach_visible_evidence_refs 的 OR 跨表全扫——
`(r.news_id=ANY(…) OR a.legacy_news_id=ANY(…))` 杀索引(双 ~69 万行 Parallel Seq Scan·
temp 51k 块·/news 热态 359ms 主罪)→ 拆两条索引路径 UNION ALL + DISTINCT ON (id) 去重
+ 外层旧排序键。两径索引建表已在(uq_news_object_refs_news_type_path news_id 打头/
uq_news_articles_legacy 部分索引·=ANY 严格算子蕴含可证)=无需补迁移(②实况修正)。
等价:OR ⟺ 径A∪径B·双命中主键去重·排序键逐字同+id 唯一兜底全序。DISTINCT ON 为 PG
专属 → 真库同参新旧对拍字节等归 Codex-DB 真核门;本文件锁 SQL 形+后处理等价(仅 legacy
命中/双键装配/limit 截断)。无真库无网。"""
from __future__ import annotations

import pytest

import src.services.providers.object_storage_service as oss

pytestmark = pytest.mark.unit


def _capture(monkeypatch, rows=None):
    captured: dict = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"] = sql
        captured["params"] = params
        return rows or []

    monkeypatch.setattr(oss, "fetch_all", fake_fetch_all)
    return captured


# ─────────────── ① SQL 形:OR 拆双索引径 ───────────────
def test_no_cross_table_or_and_union_paths_present(monkeypatch):
    captured = _capture(monkeypatch)
    oss.list_visible_news_object_refs_for_news_ids([101, 9001])
    sql = captured["sql"]
    assert "OR a.legacy_news_id" not in sql  # ★跨表 OR(杀索引根因)死法
    assert "UNION ALL" in sql
    assert "WHERE r.news_id = ANY(:news_ids)" in sql  # 径A(uq_..._news_type_path 索引)
    assert "WHERE a.legacy_news_id = ANY(:news_ids)" in sql  # 径B(uq_news_articles_legacy)
    # 其余过滤两径同带(过滤缺一径=并集变大≠等价)
    for cond in ("r.object_type = ANY(:ref_types)", "oa.object_type = ANY(:asset_types)",
                 "r.status = 'active'", "oa.status = 'active'"):
        assert sql.count(cond) == 2


def test_dedup_by_pk_and_old_order_key(monkeypatch):
    captured = _capture(monkeypatch)
    oss.list_visible_news_object_refs_for_news_ids([101])
    sql = captured["sql"]
    assert "DISTINCT ON (u.id)" in sql  # 双命中行按主键去重(=旧 OR 单份)
    assert "ORDER BY news_id, updated_at DESC, id DESC" in sql  # 外层排序=旧键逐字(全序)
    assert captured["params"]["news_ids"] == [101]
    assert sorted(captured["params"].keys()) == ["asset_types", "news_ids", "ref_types"]  # 参数零变


def test_empty_ids_short_circuits_without_sql(monkeypatch):
    captured = _capture(monkeypatch)
    assert oss.list_visible_news_object_refs_for_news_ids([]) == {}
    assert "sql" not in captured  # 零查询


# ─────────────── ② 后处理等价:legacy-only/双键/截断 ───────────────
def _ref_row(ref_id, news_id, legacy=None):
    return {"id": ref_id, "news_id": news_id, "legacy_news_id": legacy,
            "object_type": "news_snapshot", "status": "active"}


def test_legacy_only_hit_lands_on_legacy_key(monkeypatch):
    # 请求方只知 legacy id(9001):行 news_id=101(不在请求集)·legacy=9001 → 归 9001 键
    _capture(monkeypatch, rows=[_ref_row(1, 101, legacy=9001)])
    out = oss.list_visible_news_object_refs_for_news_ids([9001])
    assert [r["id"] for r in out[9001]] == [1]
    assert 101 not in out  # by_news 只含请求 ids(旧行为零变)


def test_dual_key_row_lands_on_both_requested_keys(monkeypatch):
    # 新旧 id 同请求:同一行两键各得一份(旧 keys 循环行为零变·SQL 层去重后仅一行输入)
    _capture(monkeypatch, rows=[_ref_row(1, 101, legacy=9001)])
    out = oss.list_visible_news_object_refs_for_news_ids([101, 9001])
    assert [r["id"] for r in out[101]] == [1] and [r["id"] for r in out[9001]] == [1]


def test_per_news_limit_truncates(monkeypatch):
    _capture(monkeypatch, rows=[_ref_row(i, 101) for i in range(1, 10)])
    out = oss.list_visible_news_object_refs_for_news_ids([101], per_news_limit=3)
    assert [r["id"] for r in out[101]] == [1, 2, 3]  # 截断保 SQL 返回序
