"""K-4 映射可见性端点(契约 CONTRACT-FINAL K-4)。

覆盖:① 泄露测(端点查询硬过滤 ACTIVE——假会话模拟 DB 语义:SQL 无过滤则全返、测试即红;
PROPOSED/DEMOTED/ARCHIVED 构行断言不返);② validation_stats 投影 + horizon 标注(主 T+1 /
fallback T+3 / 全缺 null / insufficient 无 t → t_stat=null);③ evidence_refs normalize
(C-0c 单 dict 兼容);④ mapping_id 两路径(corroborated + hint-only 降档)都进 impact
metadata·direct 直连不带;⑤ /events/chains 增补(mapping_confidence 直取 + metadata.mapping_id·
legacy 行 null 不炸);⑥ 端点 envelope 形状。
"""
from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

import src.services.event.event_narrative_service as narrative
import src.services.ops.ashare_mapper_service as mapper
import src.workflows.event_driven_news_workflow as wf

pytestmark = pytest.mark.unit


# ─────────────── ①③ 泄露 + normalize:假会话按 SQL 语义过滤 status ───────────────

_ROWS = [
    {"id": "AI算力:上游:300308.SZ", "topic": "AI算力", "industry_chain_node": "上游",
     "relation_type": "supplier", "relation_strength": 0.8, "status": "ACTIVE",
     "validation_stats": {"T+1": {"n": 8, "t": 2.1, "consistency": 0.75, "verdict": "validated"}},
     "evidence_refs": [{"kind": "investor_qa", "ref_id": "qa:1", "url": None, "snippet": "s",
                        "confidence_tier": 0.8, "observed_at": "2026-07-01"}]},
    {"id": "光模块:上游:300308.SZ", "topic": "光模块", "industry_chain_node": "上游",
     "relation_type": "core", "relation_strength": 0.5, "status": "ACTIVE",
     "validation_stats": None,
     "evidence_refs": {"kind": "concept_board", "bk_code": "BK1234"}},  # C-0c 存量单 dict
    {"id": "新能源车:中游:300308.SZ", "topic": "新能源车", "industry_chain_node": "中游",
     "relation_type": "core", "relation_strength": 0.9, "status": "PROPOSED",
     "validation_stats": None, "evidence_refs": []},
    {"id": "军工:下游:300308.SZ", "topic": "军工", "industry_chain_node": "下游",
     "relation_type": "core", "relation_strength": 0.9, "status": "DEMOTED",
     "validation_stats": None, "evidence_refs": []},
    {"id": "稀土:上游:300308.SZ", "topic": "稀土", "industry_chain_node": "上游",
     "relation_type": "core", "relation_strength": 0.9, "status": "ARCHIVED",
     "validation_stats": None, "evidence_refs": []},
]


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Session:
    """模拟 DB 语义:仅当 SQL 真含 status='ACTIVE' 硬过滤才滤行——过滤被删则全量返回,泄露测即红。"""

    def execute(self, statement, params=None):
        sql = str(statement)
        assert "FROM a_share_mappings" in sql
        rows = list(_ROWS)
        if "status = 'ACTIVE'" in sql:
            rows = [r for r in rows if r["status"] == "ACTIVE"]
        return _Result(rows)


def _wire(monkeypatch):
    @contextmanager
    def _scope():
        yield _Session()

    monkeypatch.setattr(mapper, "session_scope", _scope)


def test_chain_mappings_active_only_leak_gate(monkeypatch):
    _wire(monkeypatch)
    items = mapper.list_stock_chain_mappings("300308.SZ")
    assert [i["mapping_id"] for i in items] == ["AI算力:上游:300308.SZ", "光模块:上游:300308.SZ"]
    assert all(i["status"] == "ACTIVE" for i in items)
    returned_topics = {i["topic"] for i in items}
    assert not returned_topics & {"新能源车", "军工", "稀土"}  # PROPOSED/DEMOTED/ARCHIVED 不出


def test_chain_mappings_contract_projection(monkeypatch):
    _wire(monkeypatch)
    items = mapper.list_stock_chain_mappings("300308.SZ")
    top = items[0]
    assert set(top) == {"mapping_id", "topic", "node", "relation_type", "relation_strength",
                        "status", "validation_stats", "evidence_refs"}
    assert top["node"] == "上游"  # node←industry_chain_node
    assert top["validation_stats"] == {"sample_n": 8, "hit_ratio": 0.75, "t_stat": 2.1, "horizon": "T+1"}
    # ③ normalize:C-0c 存量单 dict → 包一层 list·原样保留
    assert items[1]["evidence_refs"] == [{"kind": "concept_board", "bk_code": "BK1234"}]
    assert items[1]["validation_stats"] is None


# ─────────────── ② validation_stats 投影纯函数 ───────────────

def test_validation_stats_projection_horizons():
    proj = mapper._project_validation_stats
    t1 = {"n": 8, "t": 2.1, "consistency": 0.75, "verdict": "validated"}
    t3 = {"n": 6, "t": 1.7, "consistency": 0.67, "verdict": "validated"}
    assert proj({"T+1": t1, "T+3": t3})["horizon"] == "T+1"  # 主 T+1
    fell_back = proj({"T+3": t3})
    assert fell_back == {"sample_n": 6, "hit_ratio": 0.67, "t_stat": 1.7, "horizon": "T+3"}  # fallback 标 T+3
    assert proj({}) is None and proj(None) is None and proj("not json") is None  # 全缺 null
    assert proj(json.dumps({"T+1": t1}))["sample_n"] == 8  # JSONB str 两态
    # insufficient 档(n<5 不出 t·C-2 ③)→ t_stat 诚实 null,不造假
    insufficient = proj({"T+1": {"n": 2, "consistency": 0.5, "verdict": "insufficient"}})
    assert insufficient["t_stat"] is None and insufficient["sample_n"] == 2


# ─────────────── ④ mapping_id 两路径进 impact metadata ───────────────

def _wire_workflow(monkeypatch, *, event, candidates, direct_targets=()):
    inserted: list[dict] = []
    monkeypatch.setattr(wf, "list_events_by_ids", lambda ids: [event])
    monkeypatch.setattr(wf, "candidate_impacts_for_topics", lambda topics, limit_per_topic=8: candidates)
    monkeypatch.setattr(wf, "pg_direct_stock_targets_for_event", lambda event_id: list(direct_targets))
    monkeypatch.setattr(wf, "pg_event_impact_exists", lambda event_id, ts_code: False)
    monkeypatch.setattr(wf, "pg_event_source_profile", lambda event_id: {"confidence": 0.8, "priority": 10, "tier": "t1", "source": "rss"})
    monkeypatch.setattr(wf, "pending_market_validation", lambda: {})
    monkeypatch.setattr(wf, "pg_insert_event_impact", inserted.append)
    return inserted


def test_mapping_id_on_both_mapping_paths_not_on_direct(monkeypatch):
    event = {
        "event_id": "ev-1", "event_title": "t", "polarity": "positive", "event_type": "supply_chain",
        "event_confidence": 0.6, "final_confidence": 0.6,
        "affected_topics": json.dumps(["AI算力", "半导体设备"], ensure_ascii=False),
        "metadata": {"hint_only_topics": ["AI算力"]},
    }
    candidates = [
        {"ts_code": "300308.SZ", "stock_name": "中际旭创", "topic": "AI算力", "industry_chain_node": "上游",
         "relation_strength": 0.9, "evidence": "e", "status": "ACTIVE", "id": "AI算力:上游:300308.SZ"},
        {"ts_code": "002371.SZ", "stock_name": "北方华创", "topic": "半导体设备", "industry_chain_node": "设备",
         "relation_strength": 0.9, "evidence": "e", "status": "ACTIVE", "id": "半导体设备:设备:002371.SZ"},
    ]
    inserted = _wire_workflow(
        monkeypatch, event=event, candidates=candidates,
        direct_targets=[{"ts_code": "000001.SZ", "stock_name": "平安银行", "source": "cninfo", "source_confidence": 0.9}],
    )
    wf.create_impacts_for_events(["ev-1"])
    by_code = {r["ts_code"]: r for r in inserted}
    hint_row = by_code["300308.SZ"]     # hint-only 降档路径
    corro_row = by_code["002371.SZ"]    # corroborated(文本命中)路径
    direct_row = by_code["000001.SZ"]   # direct 新闻直连(非 mapping)
    assert hint_row["metadata"]["mapping_id"] == "AI算力:上游:300308.SZ"
    assert hint_row["metadata"]["hint_only"] is True  # 降档不丢溯源
    assert corro_row["metadata"]["mapping_id"] == "半导体设备:设备:002371.SZ"
    assert "hint_only" not in corro_row["metadata"]
    assert "mapping_id" not in direct_row["metadata"]  # direct 无 mapping·不造 id


# ─────────────── ⑤ /events/chains 增补(legacy null 不炸) ───────────────

def test_load_targets_projects_mapping_fields_and_legacy_null(monkeypatch):
    rows = [
        {"id": 1, "event_id": "ev-1", "ts_code": "300308.SZ", "stock_name": "中际旭创",
         "impact_direction": "positive", "impact_level": "secondary", "mapping_confidence": 0.54,
         "final_confidence": 0.5, "metadata": {"mapping_status": "ACTIVE", "mapping_id": "AI算力:上游:300308.SZ"},
         "topic": "AI算力", "industry_chain_node": "上游", "relation_type": "supplier",
         "relation_strength": 0.8, "evidence": "e", "evidence_source": "s"},
        {"id": 2, "event_id": "ev-1", "ts_code": "000001.SZ", "stock_name": "平安银行",
         "impact_direction": "mixed", "impact_level": "direct", "mapping_confidence": None,
         "final_confidence": 0.7, "metadata": None,  # legacy 行:无 metadata
         "topic": None, "industry_chain_node": None, "relation_type": None,
         "relation_strength": None, "evidence": None, "evidence_source": None},
    ]
    monkeypatch.setattr(narrative, "fetch_all", lambda sql, params: rows)
    grouped = narrative._load_targets(["ev-1"], impact_table="event_stock_impacts", requested_ts_code=None)
    targets = {t["ts_code"]: t for t in grouped["ev-1"]}
    assert targets["300308.SZ"]["mapping_id"] == "AI算力:上游:300308.SZ"
    assert targets["300308.SZ"]["mapping_confidence"] == pytest.approx(0.54)
    assert targets["000001.SZ"]["mapping_id"] is None  # legacy null 不炸
    assert targets["000001.SZ"]["mapping_confidence"] is None


def test_load_targets_selects_metadata_column():
    import inspect

    src = inspect.getsource(narrative._load_targets)
    assert "i.metadata," in src  # metadata 列真在 SELECT(mapping_id 供给)


# ─────────────── ⑥ 端点 envelope 形状 ───────────────

def test_endpoint_envelope_shape(monkeypatch):
    import src.api.analytics_routes as routes

    monkeypatch.setattr(routes, "list_stock_chain_mappings", lambda ts_code: [{"mapping_id": "x"}])
    resp = routes.analytics_stock_chain_mappings_api("300308.SZ")
    body = resp if isinstance(resp, dict) else json.loads(resp.body)
    assert body["success"] is True and body["data"] == {"items": [{"mapping_id": "x"}]}
