"""C-0a 存储反转 · get_mapping_snapshot 形状契约 / 对拍 gate(diff 空) / TTL 缓存 /
消费侧 status='ACTIVE' 过滤(grep-all-sites) / sync+yaml 退役 / 迁移 086 迁入语义。无真库。"""
from __future__ import annotations

import inspect
import json
import logging
from contextlib import contextmanager
from pathlib import Path

import pytest

import src.services.ops.ashare_mapper_service as mapper

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── 假会话:mapping_topics/a_share_mappings 两查询按 SQL 分流 ───────────────
class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Session:
    def __init__(self, topic_rows, member_rows):
        self._topic_rows = topic_rows
        self._member_rows = member_rows

    def execute(self, statement, params=None):
        sql = str(statement)
        if "FROM mapping_topics" in sql:
            return _Result(self._topic_rows)
        if "FROM a_share_mappings" in sql:
            # ④ 成员查询必须带 status 过滤:消费档 ACTIVE-only / 打标档 ACTIVE∪PROPOSED(C-0f ①)
            assert ("status = 'ACTIVE'" in sql) or ("status IN ('ACTIVE', 'PROPOSED')" in sql)
            return _Result(self._member_rows)
        raise AssertionError(f"unexpected sql: {sql}")


def _wire_snapshot(monkeypatch, topic_rows, member_rows):
    calls = {"n": 0}

    @contextmanager
    def _scope():
        calls["n"] += 1
        yield _Session(topic_rows, member_rows)

    monkeypatch.setattr(mapper, "session_scope", _scope)
    mapper.invalidate_mapping_snapshot_cache()
    return calls



def _load_yaml_archive() -> dict:
    """直读 yaml 存档(load_mapping/MAPPING_PATH 已删·yaml 仅存作 086 迁入源·086 缺它显式 raise)。"""
    import yaml as _yaml

    raw = (_REPO_ROOT / "data" / "ashare_mapping.yaml").read_text(encoding="utf-8")
    data = _yaml.safe_load(raw) or {}
    return data if isinstance(data, dict) else {}


def _rows_from_yaml(data):
    """yaml → (topic_rows, member_rows, dropped):复刻迁移 086 迁入语义(自然键 last-wins)。"""
    topic_rows = [
        {"topic": t, "description": cfg.get("description") or "", "global_drivers": list(cfg.get("global_drivers") or []), "sector_hints": [], "status": "ACTIVE"}
        for t, cfg in data.items()
        if isinstance(cfg, dict)
    ]
    by_key: dict = {}
    dropped: list = []
    for t, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        for node, items in (cfg.get("nodes") or {}).items():
            for item in items or []:
                ts_code = item.get("ts_code")
                if not ts_code:
                    continue
                nid = f"{t}:{node}:{ts_code}"
                if nid in by_key:
                    dropped.append((nid, by_key[nid]))  # last-wins:先入者被覆盖
                by_key[nid] = {
                    "topic": t, "industry_chain_node": node, "ts_code": ts_code,
                    "stock_name": item.get("name"), "relation_type": item.get("relation_type"),
                    "relation_strength": item.get("relation_strength"), "evidence": item.get("evidence"),
                }
    return topic_rows, list(by_key.values()), dropped


def _norm(needle) -> str:
    return str(needle).lower().replace("_", " ")


def _yaml_probe_texts(data) -> set:
    """探针文本 = 全部 detect 针脚(topic/description/drivers/node 名/成员四键)的归一形。"""
    probes: set = set()
    for t, cfg in data.items():
        if not isinstance(cfg, dict):
            continue
        probes.add(_norm(t))
        if cfg.get("description"):
            probes.add(_norm(cfg["description"]))
        for d in cfg.get("global_drivers") or []:
            probes.add(_norm(d))
        for node, items in (cfg.get("nodes") or {}).items():
            probes.add(_norm(node))
            for item in items or []:
                for k in ("ts_code", "name", "relation_type", "evidence"):
                    if item.get(k):
                        probes.add(_norm(item[k]))
    return probes


# ─────────────── 形状契约(钉死·否则事件抽取静默变形) ───────────────
_TOPIC_ROWS = [
    {"topic": "AI算力", "description": "AI 训练算力", "global_drivers": ["NVIDIA", "OpenAI"], "sector_hints": ["ai", "semi"], "status": "ACTIVE"},
    {"topic": "液冷", "description": "数据中心液冷", "global_drivers": [], "sector_hints": ["ai"], "status": "ACTIVE"},
]
_MEMBER_ROWS = [
    {"topic": "AI算力", "industry_chain_node": "光模块", "ts_code": "300308.SZ", "stock_name": "中际旭创", "relation_type": "beneficiary", "relation_strength": 0.92, "evidence": "全球 800G 光模块龙头"},
    {"topic": "AI算力", "industry_chain_node": "光模块", "ts_code": "300502.SZ", "stock_name": "新易盛", "relation_type": "beneficiary", "relation_strength": 0.88, "evidence": "二供"},
    {"topic": "AI算力", "industry_chain_node": "PCB", "ts_code": "002463.SZ", "stock_name": "沪电股份", "relation_type": "supplier", "relation_strength": 0.85, "evidence": "AI 服务器 PCB"},
]


def test_snapshot_shape_contract(monkeypatch):
    _wire_snapshot(monkeypatch, _TOPIC_ROWS, _MEMBER_ROWS)
    snap = mapper.get_mapping_snapshot()
    assert set(snap) == {"AI算力", "液冷"}
    ai = snap["AI算力"]
    assert ai["description"] == "AI 训练算力" and ai["global_drivers"] == ["NVIDIA", "OpenAI"]
    assert set(ai["nodes"]) == {"光模块", "PCB"}  # 成员按 industry_chain_node 分组
    item = ai["nodes"]["光模块"][0]
    assert item["name"] == "中际旭创"  # 契约命门:item 键 name ← 列 stock_name
    assert {"ts_code", "name", "relation_type", "evidence"} <= set(item)  # detect 消费四键齐
    assert snap["液冷"]["nodes"] == {}  # 无成员 topic 也在快照(alias/占位主题不丢)


def test_snapshot_jsonb_string_roundtrip(monkeypatch):
    # JSONB 经驱动可能回字符串——入口统一转 list(不崩不丢)
    rows = [{"topic": "铜", "description": "", "global_drivers": '["Freeport", "LME"]', "sector_hints": '["macro"]', "status": "ACTIVE"}]
    _wire_snapshot(monkeypatch, rows, [])
    snap = mapper.get_mapping_snapshot()
    assert snap["铜"]["global_drivers"] == ["Freeport", "LME"] and snap["铜"]["sector_hints"] == ["macro"]


def test_non_active_topic_excluded_and_orphan_member_fallback(monkeypatch, caplog):
    topic_rows = [
        {"topic": "AI算力", "description": "d", "global_drivers": [], "sector_hints": [], "status": "ACTIVE"},
        {"topic": "旧主题", "description": "x", "global_drivers": [], "sector_hints": [], "status": "DEMOTED"},
    ]
    member_rows = [
        {"topic": "旧主题", "industry_chain_node": "n", "ts_code": "000001.SZ", "stock_name": "甲", "relation_type": "supplier", "relation_strength": 0.5, "evidence": "e"},
        {"topic": "无对照行", "industry_chain_node": "n", "ts_code": "000002.SZ", "stock_name": "乙", "relation_type": "supplier", "relation_strength": 0.5, "evidence": "e"},
    ]
    _wire_snapshot(monkeypatch, topic_rows, member_rows)
    with caplog.at_level(logging.WARNING):
        snap = mapper.get_mapping_snapshot()
    assert "旧主题" not in snap  # 非 ACTIVE topic 整体退出·其成员不复活
    assert snap["无对照行"]["nodes"]["n"][0]["name"] == "乙"  # topic 行缺失=数据缺口:裸条目兜底不丢成员
    assert any("mapping_topics 无行" in r.message for r in caplog.records)  # DE-FAB:兜底必告警


def test_snapshot_include_proposed_variant(monkeypatch):
    # C-0f ①:打标档(True)含 PROPOSED topic;消费档(默认 False)不含·互不污染(双档独立缓存)
    topic_rows = [
        {"topic": "AI算力", "description": "d", "global_drivers": [], "sector_hints": [], "status": "ACTIVE"},
        {"topic": "商业航天", "description": "p", "global_drivers": [], "sector_hints": [], "status": "PROPOSED"},
    ]
    member_rows = [
        {"topic": "商业航天", "industry_chain_node": "n", "ts_code": "600000.SH", "stock_name": "甲", "relation_type": "concept_member", "relation_strength": 0.5, "evidence": "e"},
    ]
    _wire_snapshot(monkeypatch, topic_rows, member_rows)
    consumer = mapper.get_mapping_snapshot()
    assert "商业航天" not in consumer  # 消费档:PROPOSED 不可见(默认不破现有)
    shadow = mapper.get_mapping_snapshot(include_proposed=True)
    assert shadow["商业航天"]["nodes"]["n"][0]["name"] == "甲"  # 打标档:PROPOSED 进影子链
    assert mapper.get_mapping_snapshot() is consumer  # 双档缓存独立·互不覆盖
    assert mapper.get_mapping_snapshot(include_proposed=True) is shadow


def test_snapshot_ttl_cache_and_invalidate(monkeypatch):
    calls = _wire_snapshot(monkeypatch, _TOPIC_ROWS, _MEMBER_ROWS)
    first = mapper.get_mapping_snapshot()
    assert mapper.get_mapping_snapshot() is first and calls["n"] == 1  # TTL 内回缓存·不再查库
    mapper.get_mapping_snapshot(force_refresh=True)
    assert calls["n"] == 2
    mapper.invalidate_mapping_snapshot_cache()
    mapper.get_mapping_snapshot()
    assert calls["n"] == 3
    monkeypatch.setattr(mapper.time, "monotonic", lambda: 10**9)  # 快进过 TTL
    mapper.get_mapping_snapshot()
    assert calls["n"] == 4


# ─────────────── 对拍 gate(C-0a 正确性命门):load_mapping vs snapshot 同批输入同 topic 集 ───────────────
_DUIBAI_YAML = {
    "AI算力": {
        "description": "AI 训练 / 推理算力相关产业链",
        "global_drivers": ["NVIDIA", "SK_Hynix"],
        "nodes": {
            "光模块": [
                {"ts_code": "300308.SZ", "name": "中际旭创", "relation_type": "beneficiary", "relation_strength": 0.92, "evidence": "全球 800G 光模块绝对龙头"},
            ],
            "液冷": [
                {"ts_code": "002912.SZ", "name": "高澜股份", "relation_type": "beneficiary", "relation_strength": 0.78, "evidence": "数据中心液冷散热"},
            ],
        },
        "updated_at": "2026-05-29",
    },
    "PCB": {"description": "同 AI 算力的 PCB 子集", "alias_of": "AI算力.nodes.PCB", "updated_at": "2026-05-29"},  # alias 形主题:无 nodes/drivers
    "军工": {"description": "", "global_drivers": ["Lockheed_Martin"], "nodes": {}},
}


def test_duibai_detect_topics_equivalence_fixture(monkeypatch):
    topic_rows, member_rows, dropped = _rows_from_yaml(_DUIBAI_YAML)
    assert dropped == []
    _wire_snapshot(monkeypatch, topic_rows, member_rows)
    snap = mapper.get_mapping_snapshot()
    probes = sorted(_yaml_probe_texts(_DUIBAI_YAML) | {"今日菜价播报", "sk hynix 扩产提速"})
    diffs = {
        p: (set(mapper.detect_topics(p, _DUIBAI_YAML)), set(mapper.detect_topics(p, snap)))
        for p in probes
    }
    diffs = {p: v for p, v in diffs.items() if v[0] != v[1]}
    assert diffs == {}  # gate:topic 集逐条一致·diff 必须空(snapshot 多余键被忽略无妨)


def test_duibai_detect_topics_equivalence_real_repo_yaml(monkeypatch):
    data = _load_yaml_archive()
    assert data, "存量 yaml 存档应仍可读(对拍基线)"
    topic_rows, member_rows, dropped = _rows_from_yaml(data)
    # 已知存量数据坑(报架构师):光模块.光芯片 下 长光华芯/仕佳光子 共用 688048.SH →
    # 自然键 last-wins 合并(同 C-2 ⑥/迁移 086 语义),被覆盖行(长光华芯)的 name/evidence
    # 针脚在 DB 侧天然不存在。yaml 修正该 ts_code 后此断言会失败 → 届时删掉 allowed 分支。
    dropped_ids = {nid for nid, _ in dropped}
    assert dropped_ids == {"光模块:光芯片:688048.SH"}
    dropped_probes = {_norm(r[k]) for _, r in dropped for k in ("stock_name", "evidence") if r.get(k)}
    _wire_snapshot(monkeypatch, topic_rows, member_rows)
    snap = mapper.get_mapping_snapshot()
    diffs = {}
    for p in sorted(_yaml_probe_texts(data)):
        y = set(mapper.detect_topics(p, data))
        s = set(mapper.detect_topics(p, snap))
        if y != s:
            diffs[p] = (y, s)
    unexpected = {p: v for p, v in diffs.items() if p not in dropped_probes}
    assert unexpected == {}  # gate:除已知重复键损失外 diff 必须空
    for _, (y, s) in diffs.items():
        assert s < y and (y - s) == {"光模块"}  # 已知损失只缩到该 topic·不产生任何误检


# ─────────────── ④ status 过滤 grep-all-sites + ⑤ sync/yaml 退役 + 三处喝井 ───────────────
def test_consumer_active_filter_and_grep_all_sites():
    import src.services.event.event_narrative_service as narrative

    # C-0f ①:candidate_impacts 改影子口径(ACTIVE∪PROPOSED·影响创建层破环);
    # 用户不可见由 EVENT_HIT 扇出过滤+用户读点 mapping_status 过滤保证(test_mapping_lifecycle)
    assert "AND status IN ('ACTIVE', 'PROPOSED')" in inspect.getsource(mapper.candidate_impacts_for_topics)
    assert "mapping.status = 'ACTIVE'" in inspect.getsource(narrative._load_targets)  # LATERAL 仍 ACTIVE-only
    # grep 全站点(防复发):src 下引用 a_share_mappings 的模块封闭清单——
    # 新读点必须先过「消费侧 status 纪律」再入册,否则此断言失败
    hits = set()
    for path in (_REPO_ROOT / "src").rglob("*.py"):
        if "a_share_mappings" in path.read_text(encoding="utf-8", errors="replace"):
            hits.add(path.relative_to(_REPO_ROOT).as_posix())
    assert hits == {
        "src/infrastructure/schema.py",  # DDL 快照(非读点)
        "src/services/ops/ashare_mapper_service.py",  # 唯一入口+candidate(均已过滤)
        "src/services/event/event_narrative_service.py",  # LATERAL(已过滤)
        "src/services/mapping_validation_service.py",  # 验证器=status 写方(豁免·见该文件注释)
        "src/services/ops/concept_ingest_service.py",  # C-0b 种子集=采集范围(豁免·见该文件注释:非事件消费链)
        "src/services/ops/concept_merger_service.py",  # C-0c PROPOSED 写方(只写不读消费·复活通道)
        "src/services/ops/mapping_lifecycle_service.py",  # C-0f 生命周期(status 写方·激活/补升/归档)
        "src/services/ops/mapping_evidence_service.py",  # C-1a 上调引擎(evidence 写方·一次性 max·非消费读点)
        "src/services/ops/news_cooccurrence_service.py",  # C-1b 共现扫描(证据源·扫 PROPOSED+ACTIVE·经 C-1a 写)
        "src/services/ops/announcement_evidence_service.py",  # C-1c-i 公告证据(证据源·同 C-1b 口径·经 C-1a 写)
        "src/services/ops/ir_record_service.py",  # C-1c-ii 渠道 B(候选查询 ACTIVE+PROPOSED·经 C-1a 写)
        "src/services/ops/investor_qa_service.py",  # C-1d 互动易(.SZ 范围+候选查询·经 C-1a 写)
        "src/workflows/event_driven_news_workflow.py",  # K-4 溯源注释提及(非读点·行来自 candidate_impacts_for_topics 已过滤)
    }


def test_sync_retired_yaml_declared_and_extractor_drinks_snapshot():
    import src.services.event.event_extractor_service as ext
    import src.workflows.event_driven_news_workflow as wf

    assert not hasattr(mapper, "sync_mappings_to_db")  # ⑤ sync 删除(不留可写僵尸路径)
    wf_src = inspect.getsource(wf)
    assert "sync_mappings_to_db" not in wf_src and "mapping_sync" not in wf_src  # workflow 去调用+去返回键
    ext_src = inspect.getsource(ext)
    assert "load_mapping" not in ext_src  # 三处全改喝井
    assert ext_src.count("get_mapping_snapshot(") >= 3
    yaml_head = (_REPO_ROOT / "data" / "ashare_mapping.yaml").read_text(encoding="utf-8")[:800]
    assert "已退役" in yaml_head and "20260706_086" in yaml_head  # 退役声明指向 DB 真相+迁移日期
    assert "admin/mappings/reload" not in yaml_head  # 删「reload 热生效」谎注(端点不存在)


# ─────────────── 迁移 086:迁入语义(纯函数)+ sector_hints 对照合法性 ───────────────
def test_migration_086_shape_and_seed_semantics():
    import importlib.util

    mig_path = _REPO_ROOT / "alembic" / "versions" / "20260706_086_mapping_storage_inversion.py"
    spec = importlib.util.spec_from_file_location("mig086", mig_path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    src = mig_path.read_text(encoding="utf-8")
    for frag in (
        "ADD COLUMN IF NOT EXISTS generated_by",
        "ADD COLUMN IF NOT EXISTS evidence_refs JSONB",
        "ADD COLUMN IF NOT EXISTS status",
        "CREATE TABLE IF NOT EXISTS mapping_topics",
        "ON CONFLICT (id) DO NOTHING",  # 成员迁入不动已存在行(含已验证行)
        "ON CONFLICT (topic) DO NOTHING",
        "'MANUAL_LEGACY'",
        "'ACTIVE'",
    ):
        assert frag in src
    data = _load_yaml_archive()
    members = mig._member_rows(data)
    ids = [r["id"] for r in members]
    assert ids and len(ids) == len(set(ids))  # 自然键 last-wins 后无重复
    topics = mig._topic_rows(data)
    assert {t["topic"] for t in topics} == set(data)  # 每 topic 一行(含 alias/占位)
    for t in topics:
        assert set(json.loads(t["sector_hints"])) <= mig._VALID_HINT_KEYS
    assert set(mig._SECTOR_HINTS) <= set(data)  # 对照键 ⊆ 存量 topic(防错字漂移)
    rss = json.loads((_REPO_ROOT / "data" / "rss_track_sources.json").read_text(encoding="utf-8"))
    assert mig._VALID_HINT_KEYS == {i["key"] for i in rss["industries"]}  # 12 赛道键与源文件对齐
