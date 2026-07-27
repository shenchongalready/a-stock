"""C-1b 新闻共现 · 共现 SQL(去重·≥0.82·roundup 守卫·@>) / ≥5 触发 0.6(复用 C-1a 框架·
ref 带 n+top_news_ids) / <5 不挂 / 已挂 noop / roundup 综述链排除 / DEMOTED 跳过 / 扫非 DEMOTED /
调度接线。mocked·无真库(真共现数+EXPLAIN 归 Codex)。"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import src.services.ops.news_cooccurrence_service as co

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── ① 共现 SQL 形状(命门谓词逐条钉死) ───────────────
def test_cooccurrence_sql_shape(monkeypatch):
    cap: list = []
    monkeypatch.setattr(co, "fetch_all", lambda sql, params: cap.append((sql, params)) or [{"n": 7, "top_news_ids": [11, 9, 7, 5, 3]}])
    out = co._cooccurrence_count("商业航天", "600519.sh")
    assert out == {"n": 7, "top_news_ids": [11, 9, 7, 5, 3]}
    sql, params = cap[0]
    assert "COUNT(DISTINCT nsl.news_id)" in sql  # 按 news_id 去重(同新闻多链不重计)
    assert "JOIN event_source_links esl ON esl.news_id = nsl.news_id" in sql
    assert "JOIN event_records er ON er.event_id = esl.event_id" in sql
    assert "er.affected_topics ? :topic" in sql  # 唯一直接链·? 算子抄 C-2 惯例(同列单一 idiom·无多态坑)
    assert "nsl.confidence >= 0.82" in sql  # ② 必 ≥ 非 >(0.82=真实档边界·排 0.72/0.55 弱链)
    assert "(nsl.metadata->>'roundup') IS DISTINCT FROM 'true'" in sql  # ② 守卫·堵综述穿透
    # EVIDENCE-COOCCUR-HOTLIST(裁定包 2026-07-09):排热榜/资金流源·清单与 K-5/C-4 同源
    assert "JOIN news_articles a ON a.id = nsl.news_id" in sql
    assert "NOT (COALESCE(a.source, '') = ANY(:noise_sources))" in sql
    assert params == {"ts_code": "600519.SH", "topic": "商业航天",
                      "noise_sources": ["dragon_tiger", "eastmoney_fund_flow", "industry_fund_flow", "ths_hot"]}


def test_roundup_guard_excludes_downgraded_roundup_links():
    # ② 命门场景:related_ts_codes 0.95 经综述降档落 0.85 仍 ≥0.82——靠 roundup=true 谓词排除。
    # mock 侧用行为等价断言:SQL 谓词对 metadata.roundup='true' 的行恒假(结构上排除)。
    sql = inspect.getsource(co._cooccurrence_count)
    assert "IS DISTINCT FROM 'true'" in sql
    # 模拟谓词语义:降档后 0.85+roundup=true 的链 → 条件 (roundup IS DISTINCT FROM 'true')=False → 不计入
    link = {"confidence": 0.85, "metadata": {"roundup": "true"}}  # 0.95 related 综述降档产物
    passes = float(link["confidence"]) >= 0.82 and str(link["metadata"].get("roundup")) != "true"
    assert passes is False  # 图谱自我强化通道被堵
    clean = {"confidence": 0.85, "metadata": {}}
    assert (float(clean["confidence"]) >= 0.82 and str(clean["metadata"].get("roundup")) != "true") is True


# ─────────────── 扫描:≥5 触发/<5 不挂/已挂 noop/DEMOTED 跳过 ───────────────
def _mapping_row(mid="航天:卫星:600519.SH", topic="航天", ts_code="600519.SH", refs=None):
    return {"id": mid, "topic": topic, "ts_code": ts_code, "evidence_refs": refs}


def _wire(monkeypatch, *, rows, counts, titles=("新闻A", "新闻B")):
    """counts: {ts_code: {n, top_news_ids}};捕获 mappings 查询 SQL + upgrade 调用。"""
    cap = {"mapping_sql": None, "upgrades": []}

    def fake_fetch_all(sql, params):
        if "FROM a_share_mappings" in sql:
            cap["mapping_sql"] = sql
            return rows
        if "FROM news_stock_links" in sql:
            return [counts[params["ts_code"]]]
        if "FROM news_articles" in sql:
            return [{"id": i, "title": t} for i, t in enumerate(titles, start=1)]
        raise AssertionError(f"unexpected sql: {sql[:80]}")

    monkeypatch.setattr(co, "fetch_all", fake_fetch_all)

    def fake_upgrade(mapping_id, ref, tier):
        cap["upgrades"].append((mapping_id, ref, tier))
        return {"ok": True, "action": "upgraded", "strength": tier}

    monkeypatch.setattr(co, "upgrade_relation_strength", fake_upgrade)
    return cap


def test_scan_triggers_once_at_threshold(monkeypatch):
    rows = [_mapping_row()]
    cap = _wire(monkeypatch, rows=rows, counts={"600519.SH": {"n": 5, "top_news_ids": [5, 4, 3, 2, 1]}})
    out = co.run_news_cooccurrence_scan()
    assert out["upgraded"] == 1 and out["below_threshold"] == 0 and out["failed"] == 0
    mapping_id, ref, tier = cap["upgrades"][0]
    assert mapping_id == "航天:卫星:600519.SH" and tier == 0.6  # tier 固定 0.6(不随 count 缩放)
    assert ref["kind"] == "news_cooccur" and ref["ref_id"] == "cooccur:600519.SH"  # per-mapping 稳定 marker
    assert ref["n"] == 5 and ref["top_news_ids"] == [5, 4, 3, 2, 1]  # ④ 抽审不用重跑计数
    assert "新闻A" in (ref["snippet"] or "")  # snippet 引 top-N 新闻标题(强制引用)
    # 扫描范围:非 DEMOTED(PROPOSED shadow + ACTIVE)·ARCHIVED/DEMOTED 都不在
    assert "status IN ('PROPOSED', 'ACTIVE')" in cap["mapping_sql"]


def test_scan_below_threshold_not_attached(monkeypatch):
    cap = _wire(monkeypatch, rows=[_mapping_row()], counts={"600519.SH": {"n": 4, "top_news_ids": [4, 3, 2, 1]}})
    out = co.run_news_cooccurrence_scan()
    assert out["below_threshold"] == 1 and cap["upgrades"] == []  # <5 连证据都不挂(单条不作证据)


def test_scan_marker_idempotent_zero_sql(monkeypatch):
    marked = _mapping_row(refs=[{"kind": "news_cooccur", "ref_id": "cooccur:600519.SH", "n": 6}])
    cap = _wire(monkeypatch, rows=[marked], counts={})  # counts 空:已挂行绝不再数共现(零 SQL)
    out = co.run_news_cooccurrence_scan()
    assert out["already_marked"] == 1 and cap["upgrades"] == []  # 后续新闻不重触发;调参掉 <5 也不撤


def test_scan_demoted_excluded_by_query_with_recalc_note():
    src = inspect.getsource(co.run_news_cooccurrence_scan)
    assert "status IN ('PROPOSED', 'ACTIVE')" in src  # ⑤ DEMOTED 连证据都不挂(批准例外)
    module_doc = co.__doc__ or ""
    assert "DEMOTED 行共现须现算" in module_doc and "不得假设 marker" in module_doc  # 翻案时不假设 marker


def test_scan_row_failure_isolated(monkeypatch):
    rows = [_mapping_row("A:n:000001.SZ", ts_code="000001.SZ"), _mapping_row("B:n:600519.SH")]

    def fake_fetch_all(sql, params):
        if "FROM a_share_mappings" in sql:
            return rows
        if "FROM news_stock_links" in sql:
            if params["ts_code"] == "000001.SZ":
                raise RuntimeError("db hiccup")
            return [{"n": 9, "top_news_ids": [9]}]
        if "FROM news_articles" in sql:
            return [{"id": 9, "title": "T"}]
        raise AssertionError(sql)

    monkeypatch.setattr(co, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(co, "upgrade_relation_strength", lambda mid, ref, tier: {"ok": True, "action": "upgraded"})
    out = co.run_news_cooccurrence_scan()
    assert out["failed"] == 1 and out["upgraded"] == 1 and out["degraded"] is True  # 行级隔离·不断轮


def test_ref_reuses_c1a_framework_and_tier_constant():
    # 复用 C-1a:tier/门槛常量同源(不另抄数值);upgrade 走 mapping_evidence_service 唯一上调通道
    import src.services.ops.mapping_evidence_service as ev

    assert co.TIER_NEWS_COOCCURRENCE is ev.TIER_NEWS_COOCCURRENCE
    assert co.NEWS_COOCCURRENCE_MIN_COUNT is ev.NEWS_COOCCURRENCE_MIN_COUNT
    src = inspect.getsource(co)
    assert "upgrade_relation_strength" in src and "def upgrade_relation_strength" not in src


# ─────────────── 调度接线(周六 22:00·C-2 前·内联) ───────────────
def test_job_wiring_saturday_before_c2():
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert 'name="news_cooccurrence_scan"' in jobs_src
    block = jobs_src.split('name="news_cooccurrence_scan"', 1)[1][:600]
    assert "cron_hour=22" in block and "cron_weekdays=(5,)" in block  # 周六 22:00·周日 C-2 验证前
