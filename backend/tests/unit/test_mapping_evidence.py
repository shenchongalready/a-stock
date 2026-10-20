"""C-1a 证据地基 · evidence_refs schema / 一次性上调(max·幂等 no-op·非每轮 GREATEST) /
DEMOTED 只挂不动+禁复活(洞 2) / 档位常量 / investor_qa 迁移(幂等键)。mocked·无真库。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import src.services.ops.mapping_evidence_service as ev

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── ② 档位常量(0.8/0.65/0.6·概念不上调) ───────────────
def test_tier_constants():
    assert ev.TIER_INVESTOR_QA == 0.8  # 互动易公司确认(最强·超 direct 阈)
    assert ev.TIER_ANNOUNCEMENT == 0.65
    assert ev.TIER_NEWS_COOCCURRENCE == 0.6
    assert ev.NEWS_COOCCURRENCE_MIN_COUNT == 5  # 累积 ≥5 条独立新闻才给档(C-1b)
    assert "concept" not in " ".join(ev.EVIDENCE_TIERS)  # 概念成分不作上调依据(图谱自我强化)
    assert set(ev.EVIDENCE_TIERS.values()) == {0.8, 0.65, 0.6}
    # C-1c 调研裁定④:键=ref.kind 契约枚举(investor_qa 为 C-1a 上线真相·不随草案 irm_qa 改名)
    assert set(ev.EVIDENCE_TIERS) == {"investor_qa", "ir_record", "announcement_mention", "news_cooccur"}
    assert ev.TIER_IR_RECORD == 0.8  # 渠道 B(深+北·LLM 确认·C-1c-ii)


# ─────────────── ④ schema:构造器 + 归一(C-0c 存量 dict 形) ───────────────
def test_make_evidence_ref_schema():
    ref = ev.make_evidence_ref(kind="investor_qa", ref_id="qa:600519:123", url="https://x", snippet="确认供货", confidence_tier=0.8)
    assert tuple(ref.keys()) == ev.EVIDENCE_REF_KEYS  # 键集恒等于定稿(同 K-4)
    assert ref["observed_at"]  # 缺省补当前时间
    with pytest.raises(ValueError, match="kind"):
        ev.make_evidence_ref(kind="", ref_id="x")
    with pytest.raises(ValueError, match="kind"):
        ev.make_evidence_ref(kind="announcement", ref_id=" ")


def test_normalize_evidence_refs_variants():
    legacy = {"kind": "concept_board", "board_name": "CPO"}  # C-0c 存量单 dict 形
    assert ev.normalize_evidence_refs(legacy) == [legacy]  # 包一层·原样保留
    assert ev.normalize_evidence_refs(json.dumps([legacy])) == [legacy]
    assert ev.normalize_evidence_refs(None) == []
    assert ev.normalize_evidence_refs("not json") == []
    assert ev.normalize_evidence_refs([legacy, "garbage", {"kind": "x", "ref_id": "1"}]) == [legacy, {"kind": "x", "ref_id": "1"}]


# ─────────────── ① 一次性上调(纯函数·承重) ───────────────
def _row(strength=0.5, status="ACTIVE", refs=None):
    return {"id": "t:n:600519.SH", "relation_strength": strength, "status": status, "evidence_refs": refs}


def _ref(ref_id="qa:1", kind="investor_qa"):
    return {"kind": kind, "ref_id": ref_id, "url": None, "snippet": "s", "confidence_tier": None, "observed_at": "2026-07-07"}


def test_upgrade_first_attach_lifts_to_max():
    out = ev.apply_evidence_upgrade(_row(0.5), _ref(), ev.TIER_INVESTOR_QA)
    assert out["action"] == "upgraded" and out["strength"] == 0.8  # max(0.5, 0.8)
    assert out["refs"][-1]["confidence_tier"] == 0.8  # 档位随 ref 落档


def test_upgrade_max_not_floor_when_current_higher():
    out = ev.apply_evidence_upgrade(_row(0.9), _ref(kind="announcement"), ev.TIER_ANNOUNCEMENT)
    assert out["action"] == "attached" and out["strength"] == 0.9  # max 语义·不降不重抬


def test_upgrade_idempotent_noop_by_evidence_ref():
    row = _row(0.5, refs=[_ref("qa:1")])
    out = ev.apply_evidence_upgrade(row, _ref("qa:1"), ev.TIER_INVESTOR_QA)
    assert out["action"] == "noop" and out["strength"] == 0.5 and len(out["refs"]) == 1  # 已在 refs 即全 no-op


def test_one_time_uplift_not_per_round_greatest():
    # 命门:C-1 抬 0.8 → C-2 衰减 ×0.8=0.64 → C-1 重跑同 ref → no-op·不重抬(非每轮 GREATEST)
    row = _row(0.5)
    first = ev.apply_evidence_upgrade(row, _ref("qa:7"), 0.8)
    assert first["strength"] == 0.8
    decayed = _row(0.64, refs=first["refs"])  # C-2 衰减后
    rerun = ev.apply_evidence_upgrade(decayed, _ref("qa:7"), 0.8)
    assert rerun["action"] == "noop" and rerun["strength"] == 0.64  # 静态文本不得盖过市场
    new_evidence = ev.apply_evidence_upgrade(decayed, _ref("qa:8"), 0.8)
    assert new_evidence["strength"] == 0.8  # 真·新证据才允许再抬(首挂语义)


def test_demoted_attach_only_no_revival():
    # ⑦ 洞 2(显式禁止):DEMOTED 只挂证据·strength 不动·status 不动(禁止复活·翻案走 C-2)
    row = _row(0.3, status="DEMOTED")
    out = ev.apply_evidence_upgrade(row, _ref("qa:9"), ev.TIER_INVESTOR_QA)
    assert out["action"] == "attached" and out["strength"] == 0.3  # 0.8 档也不抬
    assert len(out["refs"]) == 1  # 证据留痕(SET 不碰 status 由 test_db_wrapper_demoted_writes_refs_only 钉)


def test_upgrade_requires_idempotency_key():
    with pytest.raises(ValueError, match="kind"):
        ev.apply_evidence_upgrade(_row(), {"kind": "", "ref_id": "x"}, 0.8)
    with pytest.raises(ValueError, match="kind"):
        ev.apply_evidence_upgrade(_row(), {"kind": "qa", "ref_id": ""}, 0.8)


def test_legacy_dict_refs_preserved_on_upgrade():
    legacy = {"kind": "concept_board", "board_name": "CPO", "board_url": None}
    out = ev.apply_evidence_upgrade(_row(0.5, refs=legacy), _ref("news:1", kind="news_cooccurrence"), 0.6)
    assert out["refs"][0] == legacy and out["refs"][1]["ref_id"] == "news:1"  # 存量证据不丢


# ─────────────── DB 包装(MP-1 原子化后):单语句增量拼接+幂等门+活值抬升·不 bump updated_at ───────────────
def _wire_db(monkeypatch, row, *, returned_strength=None):
    monkeypatch.setattr(ev, "fetch_all", lambda sql, params: [dict(row)] if row else [])
    writes: list = []

    def fake_returning(sql, params):
        writes.append((sql, params))
        return None if returned_strength is None else {"relation_strength": returned_strength}

    monkeypatch.setattr(ev, "fetch_one_returning", fake_returning)
    return writes


def test_db_wrapper_upgraded_atomic_single_statement(monkeypatch):
    writes = _wire_db(monkeypatch, _row(0.5), returned_strength=0.8)
    out = ev.upgrade_relation_strength("t:n:600519.SH", _ref("qa:1"), 0.8)
    assert out == {"ok": True, "action": "upgraded", "strength": 0.8}
    sql, params = writes[0]
    # MP-1 原子形三件:增量拼接(不整组覆盖=lost-update 病灶)/(kind,ref_id) 幂等门/写时活值抬升
    assert "|| CAST(:ref_element AS jsonb)" in sql
    assert "NOT (COALESCE(evidence_refs, CAST('[]' AS jsonb)) @> CAST(:ref_key AS jsonb))" in sql
    assert "GREATEST(COALESCE(relation_strength, 0.5), CAST(:tier AS double precision))" in sql
    assert "evidence_refs = CAST(:refs AS jsonb)" not in sql  # 整组覆盖写回死法·回潮即红
    assert json.loads(params["ref_element"]) [0]["ref_id"] == "qa:1"
    assert json.loads(params["ref_element"])[0]["confidence_tier"] == 0.8  # enriched ref 入库
    assert json.loads(params["ref_key"]) == [{"kind": "investor_qa", "ref_id": "qa:1"}]
    assert "updated_at = now()" not in sql  # C-0f 归档时钟不扰


def test_db_wrapper_demoted_attach_keeps_strength(monkeypatch):
    writes = _wire_db(monkeypatch, _row(0.3, status="DEMOTED"), returned_strength=0.3)
    out = ev.upgrade_relation_strength("t:n:600519.SH", _ref("qa:2"), 0.8)
    assert out["action"] == "attached" and out["strength"] == 0.3
    sql, _ = writes[0]
    assert "WHEN status = 'DEMOTED' THEN relation_strength" in sql  # 禁复活分支并入语句(洞 2)
    assert "updated_at = now()" not in sql


def test_db_wrapper_noop_zero_write_and_missing(monkeypatch):
    writes = _wire_db(monkeypatch, _row(0.5, refs=[_ref("qa:3")]))
    out = ev.upgrade_relation_strength("t:n:600519.SH", _ref("qa:3"), 0.8)
    assert out["action"] == "noop" and writes == []  # 幂等重跑零写
    writes2 = _wire_db(monkeypatch, None)
    out2 = ev.upgrade_relation_strength("no:such:id", _ref("qa:4"), 0.8)
    assert out2["ok"] is False and out2["action"] == "missing" and writes2 == []  # 诚实报缺·不静默


def test_db_wrapper_concurrent_same_ref_race_is_noop(monkeypatch):
    # MP-1 命门:读-判窗口内并发已挂同 ref → 原子门 rowcount=0(RETURNING None)→ noop 不重挂不重抬
    writes = _wire_db(monkeypatch, _row(0.5), returned_strength=None)
    out = ev.upgrade_relation_strength("t:n:600519.SH", _ref("qa:9"), 0.8)
    assert out["ok"] is True and out["action"] == "noop"
    assert len(writes) == 1  # 语句发了但被门拦(0 行)


def test_atomic_sql_compiles_with_expected_binds():
    # BINDPARAM 门(FACTORHIST 教训):SQL 内中文意图注释不得产生 stray bindparam
    from sqlalchemy import text

    compiled = text(ev._ATOMIC_EVIDENCE_UPGRADE_SQL)
    assert set(compiled._bindparams.keys()) == {"id", "ref_element", "ref_key", "tier"}


# ─────────────── 迁移 087:investor_qa(幂等键 ts_code+pub_date+content_hash) ───────────────
def test_migration_087_investor_qa_shape():
    src = (_REPO_ROOT / "alembic/versions/20260707_087_investor_qa.py").read_text(encoding="utf-8")
    for frag in (
        "CREATE TABLE IF NOT EXISTS investor_qa",
        "ts_code",
        "pub_date",
        "main_content",
        "attached_content",
        "attached_author",
        "content_hash",
        "UNIQUE (ts_code, pub_date, content_hash)",  # 幂等键(无稳定 qa id·C-1d 发现则改用)
        'down_revision = "20260706_086"',
    ):
        assert frag in src
    assert "idx_investor_qa_ts_pub" in src  # 增量拉取锚 startDay 的索引
