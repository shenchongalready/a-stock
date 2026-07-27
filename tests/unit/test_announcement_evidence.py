"""C-1c-i 公告提及证据 · 链 A SQL(? :topic·news_id join·insights.ts_code upper) / ≥1 触发
marker ann:{ts_code} 挂 0.65(ref 取 metrics.pdf_url+evidence_snippets) / 幂等预跳 /
snippet 查失败置空不阻断 / 框架同源 / 调度接线。A 型·mocked·无真库 gate。"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import src.services.ops.announcement_evidence_service as ae

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── 链 A SQL 形状 ───────────────
def test_announcement_count_sql_shape(monkeypatch):
    cap: list = []
    monkeypatch.setattr(ae, "fetch_all", lambda sql, params: cap.append((sql, params)) or [{"n": 3, "top_news_ids": [30, 20, 10]}])
    out = ae._announcement_count("商业航天", "600519.sh")
    assert out == {"n": 3, "top_news_ids": [30, 20, 10]}
    sql, params = cap[0]
    assert "COUNT(DISTINCT ai.news_id)" in sql  # news_id 去重
    assert "FROM announcement_insights ai" in sql
    assert "JOIN event_source_links esl ON esl.news_id = ai.news_id" in sql
    assert "JOIN event_records er ON er.event_id = esl.event_id" in sql
    assert "er.affected_topics ? :topic" in sql  # 链 A·? 算子(同列单一 idiom·C-1b/C-2 惯例)
    assert "ai.ts_code = :ts_code" in sql
    assert params == {"ts_code": "600519.SH", "topic": "商业航天"}  # .upper() 归一对齐 mapping


# ─────────────── 扫描:≥1 触发 / 0 不挂 / 已挂预跳 / 失败隔离 ───────────────
def _mapping_row(mid="航天:卫星:600519.SH", topic="航天", ts_code="600519.SH", refs=None):
    return {"id": mid, "topic": topic, "ts_code": ts_code, "evidence_refs": refs}


def _wire(monkeypatch, *, rows, counts, metrics=None):
    """counts: {ts_code: {n, top_news_ids}};metrics: 首条 insights.metrics(dict 或 Exception)。"""
    cap = {"mapping_sql": None, "upgrades": []}
    default_metrics = {"pdf_url": "http://static.cninfo.com.cn/x.pdf", "evidence_snippets": ["正文:与 A 公司签订供货协议", "次条"]}

    def fake_fetch_all(sql, params):
        if "FROM a_share_mappings" in sql:
            cap["mapping_sql"] = sql
            return rows
        if "JOIN event_source_links" in sql:
            return [counts[params["ts_code"]]]
        if "SELECT news_id, metrics" in sql:
            payload = default_metrics if metrics is None else metrics
            if isinstance(payload, Exception):
                raise payload
            return [{"news_id": params["news_id"], "metrics": payload}]
        raise AssertionError(f"unexpected sql: {sql[:80]}")

    monkeypatch.setattr(ae, "fetch_all", fake_fetch_all)

    def fake_upgrade(mapping_id, ref, tier):
        cap["upgrades"].append((mapping_id, ref, tier))
        return {"ok": True, "action": "upgraded", "strength": tier}

    monkeypatch.setattr(ae, "upgrade_relation_strength", fake_upgrade)
    return cap


def test_scan_triggers_at_one_announcement(monkeypatch):
    cap = _wire(monkeypatch, rows=[_mapping_row()], counts={"600519.SH": {"n": 1, "top_news_ids": [30]}})
    out = ae.run_announcement_evidence_scan()
    assert out["upgraded"] == 1 and out["below_threshold"] == 0 and out["failed"] == 0
    mapping_id, ref, tier = cap["upgrades"][0]
    assert mapping_id == "航天:卫星:600519.SH" and tier == 0.65
    assert ref["kind"] == "announcement_mention" and ref["ref_id"] == "ann:600519.SH"  # per-mapping 单 marker
    assert ref["n"] == 1 and ref["top_news_ids"] == [30]
    assert ref["url"] == "http://static.cninfo.com.cn/x.pdf"  # 首条 metrics.pdf_url
    assert ref["snippet"] == "正文:与 A 公司签订供货协议"  # 首条 evidence_snippets(PDF 正文引用)
    assert "status IN ('PROPOSED', 'ACTIVE')" in cap["mapping_sql"]  # 扫非 DEMOTED(同 C-1b 口径)


def test_scan_zero_not_attached(monkeypatch):
    cap = _wire(monkeypatch, rows=[_mapping_row()], counts={"600519.SH": {"n": 0, "top_news_ids": []}})
    out = ae.run_announcement_evidence_scan()
    assert out["below_threshold"] == 1 and cap["upgrades"] == []


def test_scan_marker_idempotent_zero_sql(monkeypatch):
    marked = _mapping_row(refs=[{"kind": "announcement_mention", "ref_id": "ann:600519.SH", "n": 2}])
    cap = _wire(monkeypatch, rows=[marked], counts={})  # counts 空:已挂行绝不再数(零 SQL)
    out = ae.run_announcement_evidence_scan()
    assert out["already_marked"] == 1 and cap["upgrades"] == []  # 首挂后 noop(同 C-1b 幂等结构)


def test_snippet_lookup_failure_does_not_block(monkeypatch):
    cap = _wire(
        monkeypatch,
        rows=[_mapping_row()],
        counts={"600519.SH": {"n": 2, "top_news_ids": [9, 8]}},
        metrics=RuntimeError("insights query down"),
    )
    out = ae.run_announcement_evidence_scan()
    assert out["upgraded"] == 1  # DE-FAB:引用查询失败诚实置空·不阻断挂载
    _, ref, _ = cap["upgrades"][0]
    assert ref["url"] is None and ref["snippet"] is None


def test_metrics_string_and_missing_fields(monkeypatch):
    cap = _wire(
        monkeypatch,
        rows=[_mapping_row()],
        counts={"600519.SH": {"n": 1, "top_news_ids": [7]}},
        metrics=json.dumps({"evidence_snippets": []}),  # JSONB 回字符串形 + 空 snippets + 无 pdf_url
    )
    ae.run_announcement_evidence_scan()
    _, ref, _ = cap["upgrades"][0]
    assert ref["url"] is None and ref["snippet"] is None  # 缺→诚实空·不造引用


def test_scan_row_failure_isolated(monkeypatch):
    rows = [_mapping_row("A:n:000001.SZ", ts_code="000001.SZ"), _mapping_row("B:n:600519.SH")]

    def fake_fetch_all(sql, params):
        if "FROM a_share_mappings" in sql:
            return rows
        if "JOIN event_source_links" in sql:
            if params["ts_code"] == "000001.SZ":
                raise RuntimeError("db hiccup")
            return [{"n": 1, "top_news_ids": [5]}]
        if "SELECT news_id, metrics" in sql:
            return [{"news_id": 5, "metrics": {}}]
        raise AssertionError(sql)

    monkeypatch.setattr(ae, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(ae, "upgrade_relation_strength", lambda mid, ref, tier: {"ok": True, "action": "upgraded"})
    out = ae.run_announcement_evidence_scan()
    assert out["failed"] == 1 and out["upgraded"] == 1 and out["degraded"] is True


def test_reuses_c1a_framework_and_demoted_default():
    import src.services.ops.mapping_evidence_service as ev

    assert ae.TIER_ANNOUNCEMENT is ev.TIER_ANNOUNCEMENT  # 常量同源(不另抄数值)
    src = inspect.getsource(ae)
    assert "upgrade_relation_strength" in src and "def upgrade_relation_strength" not in src  # 唯一上调通道
    # DEMOTED 走框架默认(只挂不动·禁复活)由 C-1a 框架测试钉(test_mapping_evidence)·本服务无特例分支


# ─────────────── 调度接线(周六 21:00·C-1b 前) ───────────────
def test_job_wiring_saturday_2100():
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert 'name="announcement_evidence_scan"' in jobs_src
    block = jobs_src.split('name="announcement_evidence_scan"', 1)[1][:600]
    assert "cron_hour=21" in block and "cron_weekdays=(5,)" in block  # 周六 21:00(C-0b 后·C-1b 前)


def test_substantive_mention_predicates(monkeypatch):
    # EVIDENCE-ANN-SUBSTANTIVE(裁定包 2026-07-09):实质提及三谓词——
    # 跳 value_tier=low / parse_status=metadata_only;「实质 topic 提及」机器可判形 =
    # PDF 正文真抽到 evidence_snippets(空=只有标题级关联·不算确认性证据)
    import src.services.ops.announcement_evidence_service as svc

    cap: list = []
    monkeypatch.setattr(svc, "fetch_all", lambda sql, params: cap.append(sql) or [{"n": 0, "top_news_ids": []}])
    svc._announcement_count("AI算力", "300308.SZ")
    sql = cap[0]
    assert "(ai.metrics->>'value_tier') IS DISTINCT FROM 'low'" in sql
    assert "(ai.metrics->>'parse_status') IS DISTINCT FROM 'metadata_only'" in sql
    assert "jsonb_array_length(COALESCE(ai.metrics->'evidence_snippets', '[]'::jsonb)) > 0" in sql
