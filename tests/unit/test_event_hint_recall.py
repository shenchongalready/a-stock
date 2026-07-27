"""C-3 子任务二 · hint 消费接线 + 洞二两道门。

覆盖:① hint 补召回(正文不提 A 股 → hint 注入 topic·event 不再 skip·metadata 记
hint_only_topics);② 消费纪律(hint 只对 ACTIVE 生效·ACTIVE 集外不注入);③ 落库门
(hint-only → mapping_confidence ×0.6 → weak/secondary·恒不 direct);④ 扇出门
(hint-only 仅 severity 达标才 EVENT_HIT·PROPOSED 影子门优先);⑤ 降级(hint 链失败
不毁正文链);⑥ sector_hint 列进三条抽取查询。真校准表(data yaml)直接参与 ①。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import src.services.event.event_extractor_service as es
import src.services.event_query.impacts as impacts_mod
import src.workflows.event_driven_news_workflow as wf
from src.config import scoring_constants as scoring

pytestmark = pytest.mark.unit

_SRC_ROOT = Path(__file__).resolve().parents[2] / "src"


# ---------- ① / ② / ⑤ extractor 注入 ----------

def _news(sector_hint=None, text="海外某实验室发布新模型跑分报告", ts_codes=None):
    return {
        "id": 1,
        "postgres_news_id": 11,
        "title": text,
        "summary": "",
        "content": "",
        "related_industries": "",
        "related_ts_codes": ts_codes,
        "source": "rss_track",
        "sector_hint": sector_hint,
    }


def _wire_extractor(monkeypatch, *, active_topics):
    captured: dict = {}
    monkeypatch.setattr(es, "get_mapping_snapshot", lambda **kw: {t: {} for t in active_topics})
    monkeypatch.setattr(es, "existing_event_for_news_pg", lambda **kw: None)
    monkeypatch.setattr(es, "insert_event_entity_pg", lambda *a, **kw: None)

    def fake_upsert(*, event, news):
        captured["event"] = event

    monkeypatch.setattr(es, "upsert_extracted_event_pg", fake_upsert)
    return captured


def test_hint_only_recall_creates_event_and_marks_metadata(monkeypatch):
    # 正文不含任何 mapping 词(打标档 mapping 空 nodes)→ 原先 skip;hint=ai 经真校准表补召回
    captured = _wire_extractor(monkeypatch, active_topics={"AI算力", "光模块"})
    mapping = {"AI算力": {"global_drivers": [], "nodes": {}}}
    outcome = es._extract_event_from_row(_news(sector_hint="ai"), mapping, check_existing=True)
    assert outcome.created == 1 and outcome.skipped == 0
    event = captured["event"]
    topics = json.loads(event["affected_topics"]) if isinstance(event["affected_topics"], str) else event["affected_topics"]
    # 真校准表 ai → [AI算力, AI服务器, 光模块, 液冷] ∩ ACTIVE{AI算力, 光模块}·保校准表序
    assert topics == ["AI算力", "光模块"]
    assert event["metadata"]["hint_only_topics"] == ["AI算力", "光模块"]
    assert event["metadata"]["sector_hint"] == "ai"


def test_text_hit_topic_not_marked_hint_only(monkeypatch):
    # 正文命中 AI算力(node 词)→ AI算力 是 corroborated;hint 只补正文没有的 光模块
    captured = _wire_extractor(monkeypatch, active_topics={"AI算力", "光模块"})
    mapping = {"AI算力": {"global_drivers": ["英伟达"], "nodes": {}}}
    outcome = es._extract_event_from_row(_news(sector_hint="ai", text="英伟达财报超预期"), mapping)
    assert outcome.created == 1
    event = captured["event"]
    assert event["metadata"]["hint_only_topics"] == ["光模块"]  # AI算力 文本命中·不算 hint-only


def test_hint_outside_active_set_not_injected(monkeypatch):
    # 消费纪律:ACTIVE 集空(如全 PROPOSED)→ hint 不注入 → 无 topics 无直连 → 仍 skip
    _wire_extractor(monkeypatch, active_topics=set())
    mapping = {"AI算力": {"global_drivers": [], "nodes": {}}}
    outcome = es._extract_event_from_row(_news(sector_hint="ai"), mapping)
    assert outcome.skipped == 1 and outcome.reason == "no_topics_or_stock_links"


def test_no_sector_hint_zero_behavior_change(monkeypatch):
    _wire_extractor(monkeypatch, active_topics={"AI算力"})
    mapping = {"AI算力": {"global_drivers": [], "nodes": {}}}
    outcome = es._extract_event_from_row(_news(sector_hint=None), mapping)
    assert outcome.skipped == 1 and outcome.reason == "no_topics_or_stock_links"


def test_hint_failure_degrades_without_killing_text_chain(monkeypatch):
    # ACTIVE 快照炸 → hint 段显式降级返回空;正文命中链完整走完
    captured = _wire_extractor(monkeypatch, active_topics={"AI算力"})

    def boom(**kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(es, "get_mapping_snapshot", boom)
    mapping = {"AI算力": {"global_drivers": ["英伟达"], "nodes": {}}}
    outcome = es._extract_event_from_row(_news(sector_hint="ai", text="英伟达财报超预期"), mapping)
    assert outcome.created == 1
    assert "hint_only_topics" not in captured["event"]["metadata"]


# ---------- ③ 落库门(workflow 降档) ----------

def _wire_workflow(monkeypatch, *, event, candidates):
    inserted: list[dict] = []
    monkeypatch.setattr(wf, "list_events_by_ids", lambda ids: [event])
    monkeypatch.setattr(wf, "candidate_impacts_for_topics", lambda topics, limit_per_topic=8: candidates)
    monkeypatch.setattr(wf, "pg_direct_stock_targets_for_event", lambda event_id: [])
    monkeypatch.setattr(wf, "pg_event_impact_exists", lambda event_id, ts_code: False)
    monkeypatch.setattr(wf, "pg_event_source_profile", lambda event_id: {"confidence": 0.8, "priority": 10, "tier": "t1", "source": "rss"})
    monkeypatch.setattr(wf, "pending_market_validation", lambda: {})
    monkeypatch.setattr(wf, "pg_insert_event_impact", inserted.append)
    return inserted


def _event(*, event_type="supply_chain", hint_only=("AI算力",)):
    return {
        "event_id": "ev-1",
        "event_title": "海外算力周报",
        "polarity": "positive",
        "event_type": event_type,
        "event_confidence": 0.6,
        "final_confidence": 0.6,
        "affected_topics": json.dumps(["AI算力", "半导体设备"], ensure_ascii=False),
        "metadata": {"source": "event_extractor_service", "hint_only_topics": list(hint_only), "sector_hint": "ai"},
    }


def _candidate(topic, strength=0.9):
    return {"ts_code": "300308.SZ", "stock_name": "中际旭创", "topic": topic,
            "industry_chain_node": "上游", "relation_strength": strength, "evidence": "e", "status": "ACTIVE"}


def test_storage_gate_discounts_hint_only_to_weak_or_secondary(monkeypatch):
    inserted = _wire_workflow(
        monkeypatch,
        event=_event(event_type="supply_chain"),
        candidates=[_candidate("AI算力", 0.9), _candidate("半导体设备", 0.9)],
    )
    result = wf.create_impacts_for_events(["ev-1"])
    assert result["created"] == 2
    hint_row = next(r for r in inserted if "[hint]" in r["impact_path"])
    text_row = next(r for r in inserted if "[hint]" not in r["impact_path"])
    # hint-only:0.9×0.6=0.54 → weak(<0.6);落库不丢、诚实标弱
    assert hint_row["mapping_confidence"] == pytest.approx(0.54)
    assert hint_row["impact_level"] == "weak"
    assert hint_row["metadata"]["hint_only"] is True
    assert hint_row["metadata"]["severity_qualified"] is False
    # 文本命中:不打折·0.9 → direct;metadata 不带 hint 键
    assert text_row["mapping_confidence"] == pytest.approx(0.9)
    assert text_row["impact_level"] == "direct"
    assert "hint_only" not in text_row["metadata"]


def test_storage_gate_severity_whitelist_marks_qualified(monkeypatch):
    inserted = _wire_workflow(monkeypatch, event=_event(event_type="earnings"), candidates=[_candidate("AI算力", 0.5)])
    wf.create_impacts_for_events(["ev-1"])
    row = inserted[0]
    assert row["metadata"] == {"source": "event_driven_news_workflow", "mapping_status": "ACTIVE",
                               "hint_only": True, "severity_qualified": True}
    assert row["impact_level"] == "weak"  # 0.5×0.6=0.3·severity 只开扇出、不改降档


def test_hint_only_discount_never_reaches_direct():
    # 常量关系锁:满强 1.0 打折后仍 < direct 阈 → hint-only 数学上恒 weak/secondary
    assert 1.0 * scoring.EVENT_HINT_ONLY_MAPPING_DISCOUNT < scoring.EVENT_WORKFLOW_DIRECT_MAPPING_CONFIDENCE
    assert wf._mapping_impact_level(1.0 * scoring.EVENT_HINT_ONLY_MAPPING_DISCOUNT) in ("weak", "secondary")


def test_hint_only_topic_set_tolerates_jsonb_str_and_garbage():
    assert wf._hint_only_topic_set({"hint_only_topics": ["X", ""]}) == {"X"}
    assert wf._hint_only_topic_set(json.dumps({"hint_only_topics": ["Y"]})) == {"Y"}
    assert wf._hint_only_topic_set("not json") == set()
    assert wf._hint_only_topic_set(None) == set()


# ---------- ④ 扇出门(写口) ----------

def _fanout_calls(monkeypatch, metadata):
    calls: list[dict] = []
    monkeypatch.setattr(impacts_mod, "fetch_one_returning", lambda sql, params: {"id": 7})
    import src.services.action_queue_producers as producers

    monkeypatch.setattr(producers, "produce_event_hits", lambda **kw: calls.append(kw))
    impacts_mod.insert_event_impact({
        "event_id": "ev-1", "ts_code": "300308.SZ", "stock_name": "中际旭创",
        "impact_direction": "positive", "impact_level": "weak", "impact_path": "p",
        "mapping_confidence": 0.54, "final_confidence": 0.5, "market_validation": {},
        "reasoning": None, "risks": "r", "metadata": metadata,
    })
    return calls


def test_fanout_gate_hint_only_low_severity_stores_but_no_event_hit(monkeypatch):
    assert _fanout_calls(monkeypatch, {"mapping_status": "ACTIVE", "hint_only": True, "severity_qualified": False}) == []


def test_fanout_gate_hint_only_severity_qualified_fans_out(monkeypatch):
    calls = _fanout_calls(monkeypatch, {"mapping_status": "ACTIVE", "hint_only": True, "severity_qualified": True})
    assert len(calls) == 1 and calls[0]["event_impact_id"] == 7


def test_fanout_gate_proposed_shadow_wins_over_severity(monkeypatch):
    # 泄露不回归:EVENT_HIT 不见 PROPOSED——影子门先于 severity(hint 达标也不放)
    assert _fanout_calls(monkeypatch, {"mapping_status": "PROPOSED", "hint_only": True, "severity_qualified": True}) == []


def test_fanout_gate_corroborated_paths_unchanged(monkeypatch):
    assert len(_fanout_calls(monkeypatch, {"mapping_status": "ACTIVE"})) == 1  # 映射链文本命中
    assert len(_fanout_calls(monkeypatch, {})) == 1  # direct 新闻直连(不带 mapping_status)恒可告警


# ---------- ⑥ sector_hint 列进三条抽取查询 ----------

def test_extraction_queries_select_sector_hint():
    source = (_SRC_ROOT / "services" / "event_query" / "news_candidates.py").read_text(encoding="utf-8")
    assert source.count("a.sector_hint,") == 3  # 三条 list_news_for_event_extraction* 各一处
