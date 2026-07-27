"""C-4 子一 · untagged 聚类 + LLM 提议 + 四态 slug 硬去重(mocked LLM·无网无库)。

覆盖 DoD:untagged 识别口径 / 钉子一门槛(size<5 或无共享锚不提·junk 锚不作锚)/
钉子二四态 slug 去重(pending AUTO + ARCHIVED 拒态都不重提·查询不筛 kind/status)/
evidence 形状 + 无据不入 / kind=AUTO 不入 _active_themes / 钉子三 name↔evidence 可溯
(evidence 由簇确定性组装·LLM 无法伪造)/ 抽审闸(无 cron/task 注册·不 auto-live)。
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import src.services.news.theme_auto_propose_service as tap

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── untagged 识别口径(源断言·SQL 形) ───────────────

def test_untagged_query_shape():
    src = inspect.getsource(tap._load_untagged_news)
    assert "LEFT JOIN news_theme_tags nt" in src and "nt.news_id IS NULL" in src  # 无任何 tag = untagged
    assert "sl.confidence >= :entity_min_confidence" in src  # A-1 实体锚门槛(0.82·同 C-1b)
    assert "(sl.metadata->>'roundup') IS DISTINCT FROM 'true'" in src  # 综述票不作锚
    assert "<> 'RETRACTED'" in src
    # Amend 2①:market-data 噪声源不入池(行情播报≠新兴题材)——清单钉死 query.py 信号播报四源
    assert "NOT (COALESCE(a.source, '') = ANY(:noise_sources))" in src
    assert tap._NOISE_SOURCES == ("dragon_tiger", "eastmoney_fund_flow", "industry_fund_flow", "ths_hot")


# ─────────────── 钉子一·聚簇门槛(纯函数) ───────────────

def _news(news_id, ts_codes=None, hint=None, title="t"):
    return {"id": news_id, "title": title, "sector_hint": hint, "ts_codes": ts_codes}


def test_cluster_gate_size_below_threshold_rejected():
    rows = [_news(i, ts_codes="000001.SZ") for i in range(4)]  # 共享锚但 size=4 < 5
    clusters, stats = tap._cluster_untagged(rows, {})
    assert clusters == [] and stats["gated_out_size"] == 1


def test_cluster_gate_no_shared_anchor_scattered_sand():
    rows = [_news(i, ts_codes=f"00000{i}.SZ") for i in range(5)]  # 五条各自实体·无共享
    clusters, _ = tap._cluster_untagged(rows, {})
    assert clusters == []  # 散沙不进 LLM


def test_cluster_passes_gate_with_shared_concept_anchor():
    boards = {f"00000{i}.SZ": ["固态电池"] for i in range(5)}
    rows = [_news(i, ts_codes=f"00000{i}.SZ", hint="energy") for i in range(5)]
    clusters, _ = tap._cluster_untagged(rows, boards)
    assert len(clusters) == 1
    cluster = clusters[0]
    assert cluster["anchors"] == [("concept", "固态电池")]
    assert cluster["size"] == 5 and cluster["news_ids"] == [0, 1, 2, 3, 4]
    assert cluster["sector_hints"] == {"energy": 5}  # hint 只作特征·不成锚


def test_cluster_subset_dominated_and_same_set_merged():
    boards = {f"0000{i:02d}.SZ": ["固态电池"] for i in range(6)}
    rows = [_news(i, ts_codes=f"0000{i:02d}.SZ") for i in range(6)]
    rows += [_news(10 + i, ts_codes="000100.SZ") for i in range(5)]  # 同一票 5 条(entity 桶)
    boards["000100.SZ"] = ["固态电池"]  # 该票也在 board → entity 桶 ⊂ concept 桶
    clusters, stats = tap._cluster_untagged(rows, boards)
    assert len(clusters) == 1 and stats["dominated"] == 1  # 碎片簇被支配丢弃
    assert clusters[0]["size"] == 11


def test_concept_anchor_denylist_filtered(monkeypatch):
    # junk board(周期股)不作共享锚——防从 C-0c 已 deny 的噪声 board 重聚出 junk 主题
    rows_from_db = [
        {"ts_code": "000001.SZ", "board_name": "周期股"},
        {"ts_code": "000001.SZ", "board_name": "固态电池"},
    ]
    monkeypatch.setattr(tap, "fetch_all", lambda sql, params: rows_from_db)
    out = tap._concept_boards_by_code()
    assert out == {"000001.SZ": ["固态电池"]}


# ─────────────── run:evidence 形状/可溯·四态 slug 门·无据不入 ───────────────

def _wire_run(monkeypatch, *, news_rows, boards, existing_keys=frozenset(), insert_ok=True):
    inserted: list[dict] = []
    ledger: list[tuple[str, str]] = []
    monkeypatch.setattr(tap, "_load_untagged_news", lambda **kw: news_rows)
    monkeypatch.setattr(tap, "_concept_boards_by_code", lambda: boards)
    monkeypatch.setattr(tap, "_existing_cluster_keys", lambda keys: {k for k in keys if k in existing_keys or existing_keys == {"*"}})
    monkeypatch.setattr(tap, "_record_processed", lambda key, outcome: ledger.append((key, outcome)))

    def fake_insert(**kw):
        if insert_ok:
            inserted.append(kw)
        return insert_ok

    monkeypatch.setattr(tap, "_insert_auto_theme", lambda **kw: fake_insert(**kw))
    return inserted, ledger


_BOARDS = {f"00000{i}.SZ": ["固态电池"] for i in range(5)}
_ROWS = [_news(i, ts_codes=f"00000{i}.SZ", hint="energy", title=f"固态电池新闻{i}") for i in range(5)]


def _llm_reply(name="固态电池", slug="solid-state-battery", **extra):
    return json.dumps({"name": name, "slug": slug, "description": "d", "category": "产业链", "skip": False, **extra}, ensure_ascii=False)


def test_run_proposes_with_traceable_evidence(monkeypatch):
    inserted, _ledger = _wire_run(monkeypatch, news_rows=_ROWS, boards=_BOARDS)
    out = tap.run_theme_auto_propose(lambda prompt: _llm_reply())
    assert out["proposed"] == 1 and out["llm_calls"] == 1
    row = inserted[0]
    assert row["slug"] == "solid-state-battery"
    evidence = row["evidence"]
    # evidence 形状(六键)+ 钉子三可溯:concepts/entities 全部来自簇锚(确定性组装)
    assert set(evidence) == {"news_ids", "concepts", "entities", "proposed_at", "cluster_size", "cluster_key"}
    assert evidence["concepts"] == ["固态电池"] and evidence["entities"] == []
    assert evidence["news_ids"] == [0, 1, 2, 3, 4] and evidence["cluster_size"] == 5
    assert evidence["cluster_key"] == tap._cluster_key([("concept", "固态电池")])  # 确定性指纹落库
    assert out["review_package"]["proposals"][0]["slug"] == "solid-state-battery"  # 抽审包


def test_run_llm_cannot_forge_evidence(monkeypatch):
    # LLM 输出里塞 evidence/news_ids 也被忽略——evidence 只认簇组装(钉子三防伪基础)
    inserted, _ledger = _wire_run(monkeypatch, news_rows=_ROWS, boards=_BOARDS)
    tap.run_theme_auto_propose(lambda prompt: _llm_reply(evidence={"news_ids": [999]}, news_ids=[999]))
    assert inserted[0]["evidence"]["news_ids"] == [0, 1, 2, 3, 4]


def test_cluster_key_deterministic_order_independent():
    key = tap._cluster_key([("concept", "固态电池"), ("entity", "000001.SZ")])
    assert key == tap._cluster_key([("entity", "000001.SZ"), ("concept", "固态电池")])  # 锚序无关
    assert key != tap._cluster_key([("concept", "固态电池")])
    assert len(key) == 16


def test_second_run_idempotent_blocked_before_llm(monkeypatch):
    # Amend 1 命门·真两轮混合 outcome:首轮做完(3 簇 < cap·无 degraded 截断)——
    # 1 proposed + 1 llm_skipped + 1 noise_name **全部入账 ledger** →
    # 二轮同参 cluster_key 全撞、确定性主门在 LLM 前拦:proposed=0 且零 LLM call
    boards = {}
    rows = []
    for group in range(3):
        for i in range(5):
            code = f"00{group}{i:02d}.SZ"
            boards[code] = [f"板{group}"]
            rows.append(_news(group * 10 + i, ts_codes=code, title=f"板{group}新闻{i}"))

    def llm_round_one(prompt):
        if "板0" in prompt:
            return _llm_reply(name="主题零", slug="theme-0")  # → proposed
        if "板1" in prompt:
            return json.dumps({"skip": True})  # → llm_skipped(弃权=终态)
        return _llm_reply(name="板2资金流入", slug="theme-2")  # → noise_name 拒

    inserted, ledger = _wire_run(monkeypatch, news_rows=rows, boards=boards)
    first = tap.run_theme_auto_propose(llm_round_one)
    assert first["proposed"] == 1 and first["llm_calls"] == 3
    assert first["degraded"] is False  # 三轮 amend①:noise/skip 是终态拒绝非降级·首轮 degraded=false
    assert sorted(outcome for _, outcome in ledger) == ["llm_skipped", "noise_name", "proposed"]  # 全处理态入账
    first_keys = {key for key, _ in ledger}
    assert len(first_keys) == 3

    def llm_must_not_be_called(prompt):
        raise AssertionError("同簇二轮必须挡在 LLM 前·不烧 call")

    inserted_round_two, ledger_round_two = _wire_run(monkeypatch, news_rows=rows, boards=boards, existing_keys=first_keys)
    second = tap.run_theme_auto_propose(llm_must_not_be_called)
    assert second["proposed"] == 0 and second["llm_calls"] == 0  # 二轮零增·零 call(含 skip/拒名簇)
    assert set(second["skipped_cluster_exists"]) == first_keys  # ledger 全撞
    assert inserted_round_two == [] and ledger_round_two == [] and not second["degraded"]


def test_cluster_key_gate_reads_ledger_all_outcomes():
    # 去重单一真相 = 处理台账(themes.evidence.cluster_key 只作溯源);查询无 outcome 过滤=全处理态覆盖
    src = inspect.getsource(tap._existing_cluster_keys)
    sql = src[src.index("SELECT") : src.index('",')]
    assert "FROM theme_auto_processed_clusters" in sql
    assert "outcome" not in sql and "kind" not in sql and "status" not in sql
    record_src = inspect.getsource(tap._record_processed)
    assert "ON CONFLICT (cluster_key) DO NOTHING" in record_src


def test_cluster_gate_distinct_codes_single_company_event(monkeypatch):
    # Amend 2①:单公司事件簇(金力永磁业绩预增类)——size=5 过 size 门但 distinct ts_code=1 < 3 → 拦
    rows = [_news(i, ts_codes="300748.SZ", title=f"金力永磁业绩预增{i}") for i in range(5)]
    clusters, stats = tap._cluster_untagged(rows, {})
    assert clusters == [] and stats["gated_out_codes"] == 1
    # 3 票及以上照常过门(_ROWS 5 票)
    clusters_ok, _ = tap._cluster_untagged(_ROWS, _BOARDS)
    assert len(clusters_ok) == 1 and clusters_ok[0]["distinct_codes"] == 5


def test_migration_091_ledger_shape():
    src = (_REPO_ROOT / "alembic/versions/20260708_091_theme_auto_processed_ledger.py").read_text(encoding="utf-8")
    assert 'revision = "20260708_091"' in src and 'down_revision = "20260708_090"' in src
    assert "theme_auto_processed_clusters" in src and "cluster_key VARCHAR PRIMARY KEY" in src


def test_noise_frame_name_rejected_not_inserted(monkeypatch):
    # Amend 2③:热榜/资金流框架名——LLM 起了也拦在入库外(尾缀与中缀都拦);
    # 二轮抽审扩:板块调整/涨价/扰动(漏网样本逐一回归钉)
    for noise_name in ("国产芯片热榜", "半导体与机床工具资金流入", "电力设备资金流入与公司事件", "PCB板块热度",
                       "AI硬件相关板块调整", "化工材料涨价", "钨矿资源供应扰动"):
        inserted, ledger = _wire_run(monkeypatch, news_rows=_ROWS, boards=_BOARDS)
        out = tap.run_theme_auto_propose(lambda prompt, n=noise_name: _llm_reply(name=n))
        assert out["proposed"] == 0 and inserted == []
        # 三轮抽审 amend①:noise_name=终态拒绝(正常计数·已入 ledger)·非 degrade——首轮 degraded=false
        assert len(out["noise_name_rejected"]) == 1 and out["noise_name_rejected"][0]["name"] == noise_name
        assert out["degraded"] is False and out["degrade_reasons"] == []
        assert ledger == [(tap._cluster_key([("concept", "固态电池")]), "noise_name")]
    # legit 底层主题名不受影响
    inserted, _ledger = _wire_run(monkeypatch, news_rows=_ROWS, boards=_BOARDS)
    assert tap.run_theme_auto_propose(lambda prompt: _llm_reply(name="国产芯片"))["proposed"] == 1


def test_prompt_v3_anchor_must_reflect():
    # prompt v3:锚显式钉进指令(比抽象规则硬)——名↔锚不符残留由人工收养闸兜底
    cluster = {"anchors": [("concept", "区块链"), ("entity", "300059.SZ")], "news_ids": [1], "size": 5,
               "distinct_codes": 4, "sector_hints": {}}
    prompt = tap._propose_prompt(cluster, ["标题"])
    assert "本簇锚定于:区块链、300059.SZ" in prompt
    assert "不得从新闻标题引申出锚以外的概念" in prompt


def test_run_bad_shape_and_honest_skip_not_inserted(monkeypatch):
    inserted, ledger = _wire_run(monkeypatch, news_rows=_ROWS, boards=_BOARDS)
    out = tap.run_theme_auto_propose(lambda prompt: json.dumps({"slug": "x", "skip": False}))  # 缺 name
    assert out["proposed"] == 0 and inserted == []
    # 一致性不变式:shape_invalid=终态拒绝(正常计数·已入 ledger)·非 degrade
    assert len(out["shape_invalid_rejected"]) == 1
    assert out["degraded"] is False and out["degrade_reasons"] == []
    assert ledger[-1][1] == "shape_invalid"
    out2 = tap.run_theme_auto_propose(lambda prompt: json.dumps({"skip": True}))  # LLM 诚实弃权
    assert out2["proposed"] == 0 and out2["llm_skipped"] and not out2["degrade_reasons"]


def test_run_no_evidence_terminal_not_degrade(monkeypatch):
    # 防御分支(过门簇必有锚·人造无锚簇直喂):no_evidence=终态拒绝·非 degrade·入 ledger
    fake_cluster = {"anchors": [], "news_ids": [1, 2, 3, 4, 5], "size": 5, "distinct_codes": 3, "sector_hints": {}}
    inserted, ledger = _wire_run(monkeypatch, news_rows=_ROWS, boards=_BOARDS)
    monkeypatch.setattr(tap, "_cluster_untagged", lambda rows, boards: ([fake_cluster], {}))
    out = tap.run_theme_auto_propose(lambda prompt: _llm_reply())
    assert out["proposed"] == 0 and inserted == []
    assert len(out["no_evidence_rejected"]) == 1
    assert out["degraded"] is False and out["degrade_reasons"] == []
    assert ledger == [(tap._cluster_key([]), "no_evidence")]


def test_run_call_guard_truncates(monkeypatch):
    boards = {}
    rows = []
    for group in range(3):  # 三个独立簇
        for i in range(5):
            code = f"00{group}{i:02d}.SZ"
            boards[code] = [f"板{group}"]
            rows.append(_news(group * 10 + i, ts_codes=code))
    _wire_run(monkeypatch, news_rows=rows, boards=boards)
    out = tap.run_theme_auto_propose(lambda prompt: json.dumps({"skip": True}), max_calls=2)
    assert out["llm_calls"] == 2
    assert any(r["stage"] == "call_guard" for r in out["degrade_reasons"])  # 周级护栏留痕


# ─────────────── AUTO 第三态·不入打标 + 抽审闸(不 auto-live) ───────────────

def test_auto_kind_written_and_active_themes_stays_system_only():
    insert_src = inspect.getsource(tap._insert_auto_theme)
    assert "'AUTO'" in insert_src  # kind='AUTO' 落库
    import src.services.news.news_theme_service as nts

    active_src = inspect.getsource(nts._active_themes)
    assert "kind = 'SYSTEM'" in active_src  # 打标 SYSTEM-only·AUTO 永不进 run_news_theme_tagging


def test_weekly_job_registered_after_review_gate_lifted():
    # 修复车D MP-2 取代原「零接线」抽审闸断言:首轮抽审 PASS → 周级 job 注册(周日 22:00·
    # C-2/C-0f 链后);task_handler 仍零接线(内联 job·非 task queue)
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert 'name="theme_auto_propose"' in jobs_src and "cron_weekdays=(6,)" in jobs_src
    assert "def job_theme_auto_propose" in jobs_src
    parts = (_REPO_ROOT / "src/services/task_handler_parts").rglob("*.py")
    assert all("theme_auto_propose" not in p.read_text(encoding="utf-8") for p in parts)


def test_migration_090_shape():
    src = (_REPO_ROOT / "alembic/versions/20260708_090_theme_auto_evidence.py").read_text(encoding="utf-8")
    assert 'revision = "20260708_090"' in src and 'down_revision = "20260708_089"' in src
    assert "ALTER TABLE themes ADD COLUMN IF NOT EXISTS evidence JSONB" in src
