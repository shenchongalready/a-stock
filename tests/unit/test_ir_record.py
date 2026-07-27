"""C-1c-ii ir_record · 分页三停止/pageSize=30/标题正则容错/code_to_ts_code 复用+禁 _infer/
HK 剔/幂等键/LLM mock 确认→0.8·拒绝→不挂·无引用→不入/llm_verdicts 缓存/预算停轮/迁移 088/
调度接线。mocked·无网无真库(088 apply+真拉+真 LLM 归 Codex)。"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import src.services.ops.ir_record_service as ir

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── 标题正则(松筛容错·探针变体) ───────────────
@pytest.mark.parametrize(
    "title,hit",
    [
        ("某某公司投资者关系活动记录表", True),
        ("投资者活动关系记录表", True),  # 001237 错字变体(探针实抓)
        ("2026年6月投资者关系活动记录表(二)", True),
        ("关于召开投资者说明会的公告", False),
        ("2025年年度报告", False),
        ("投资者关系管理制度", False),
    ],
)
def test_title_pattern_tolerant(title, hit):
    assert bool(ir.IR_TITLE_PATTERN.search(title)) is hit


# ─────────────── fetch:分页三停止 + payload 契约 ───────────────
def _row(ann_id, sec_code="000001", title="投资者关系活动记录表", when="2026-07-06"):
    return {"announcementId": ann_id, "secCode": sec_code, "announcementTitle": title, "announcementTime": when, "adjunctUrl": "finalpage/x.PDF", "orgId": "gssz0000001"}


def _wire_fetch(monkeypatch, pages):
    """pages: list of (rows, hasMore, extra);捕获 payload 序列 + upsert 参数。"""
    cap = {"payloads": [], "inserts": []}

    def fake_post(payload):
        cap["payloads"].append(dict(payload))
        rows, has_more, extra = pages[len(cap["payloads"]) - 1]
        return {"announcements": rows, "hasMore": has_more, **extra}

    monkeypatch.setattr(ir, "_post_cninfo", fake_post)
    # C-1c-ii-FIX:execute 返 rowcount——默认返 1(真新增);duplicate 用例单独覆写
    monkeypatch.setattr(ir, "execute", lambda sql, params: (cap["inserts"].append((sql, params)) or 1))
    import src.services.data_sync.data_source_health_service as hs

    monkeypatch.setattr(hs, "record_source_health", lambda **kw: cap.setdefault("health", []).append(kw))
    return cap


def test_fetch_stops_on_short_page_and_payload_contract(monkeypatch):
    full = [_row(f"a{i}") for i in range(30)]
    cap = _wire_fetch(monkeypatch, [(full, True, {}), ([_row("b1")], True, {})])
    out = ir.fetch_ir_records(days=7)
    assert out["pages"] == 2 and out["inserted"] == 31  # 本页 <30 → 停(hasMore 仍 true 也停)
    p1 = cap["payloads"][0]
    assert p1["searchkey"] == "投资者关系活动记录表" and p1["column"] == ""
    assert p1["pageSize"] == "30" and p1["pageNum"] == "1"  # pageSize=30 硬编码(50 重复第一页·禁用)
    assert p1["isHLtitle"] == "false"  # 关高亮·防 <em> 打断标题正则
    assert cap["payloads"][1]["pageNum"] == "2"


def test_fetch_stops_on_hasmore_false_ignores_totalpages(monkeypatch):
    full = [_row(f"c{i}") for i in range(30)]
    # totalpages=99 谎报·hasMore=false 就停(totalpages 禁作循环边界)
    cap = _wire_fetch(monkeypatch, [(full, False, {"totalpages": 99})])
    out = ir.fetch_ir_records(days=7)
    assert out["pages"] == 1 and len(cap["payloads"]) == 1
    # 反向:totalpages=1 谎报·hasMore=true 且满页 → 继续翻(page4 还有行的探针教训)
    cap2 = _wire_fetch(monkeypatch, [(full, True, {"totalpages": 1}), ([], False, {})])
    out2 = ir.fetch_ir_records(days=7)
    assert out2["pages"] == 2
    fetch_code = "\n".join(line.split("#")[0] for line in inspect.getsource(ir.fetch_ir_records).splitlines())
    assert "totalpages" not in fetch_code  # 结构级:代码根本不读它(注释提及不算)


def test_fetch_row_filters_and_idempotency(monkeypatch):
    rows = [
        _row("k1"),  # ✓ 000001→.SZ
        _row("k2", sec_code="920008"),  # ✓ 北交所新主板(code_to_ts_code 修法)
        _row("k3", sec_code="00700"),  # HK 5 位 → 推不出 A 股后缀 → 剔
        _row("", sec_code="000002"),  # 缺 announcementId → 诚实丢(DE-FAB)
        _row("k5", title="关于召开投资者说明会的公告"),  # 标题不中 → 滤
        {**_row("k6"), "announcementTime": None, "announcementDate": None},  # 缺时间 → 丢
    ]
    cap = _wire_fetch(monkeypatch, [(rows, False, {})])
    out = ir.fetch_ir_records(days=7)
    assert out["inserted"] == 2 and out["skipped_market"] == 1 and out["skipped_no_id"] == 1
    assert out["filtered_title"] == 1 and out["skipped_no_date"] == 1
    sql, params = cap["inserts"][0]
    assert "ON CONFLICT (announcement_id) DO NOTHING" in sql  # 幂等键(裁定 A 案)
    assert params["ts_code"] == "000001.SZ"
    assert cap["inserts"][1][1]["ts_code"] == "920008.BJ"  # DT-SEATS 修法生效
    assert params["adjunct_url"].startswith("http://static.cninfo.com.cn/")


def test_fetch_rowcount_splits_inserted_vs_duplicate(monkeypatch):
    # C-1c-ii-FIX:DO NOTHING 冲突返 0 → duplicate·非 inserted(计数/health 信号诚实)
    rows = [_row("n1"), _row("n2"), _row("n3")]
    cap = _wire_fetch(monkeypatch, [(rows, False, {})])
    rowcounts = iter([1, 0, 0])  # n1 真新增·n2/n3 幂等键命中
    monkeypatch.setattr(ir, "execute", lambda sql, params: (cap["inserts"].append((sql, params)) or next(rowcounts)))
    out = ir.fetch_ir_records(days=7)
    assert out["inserted"] == 1 and out["duplicate"] == 2 and out["seen"] == 3
    assert cap["health"][0]["sample_size"] == 1  # health 用真新增(重拉窗口重叠不再虚报)
    assert set(out) >= {"pages", "seen", "inserted", "duplicate", "filtered_title", "skipped_no_id", "skipped_market", "skipped_no_date", "error", "degraded"}


def test_code_resolution_reuses_zt_pool_no_local_heuristic():
    src = inspect.getsource(ir)
    assert "code_to_ts_code(" in src  # 契约:复用 eastmoney_zt_pool_service(920/900 已修)
    # 严禁本地 9 段启发式:两函数不得被调用(docstring 提名不算·带括号=调用形)
    assert "_infer_ts_code(" not in src and "_suffix_from_org_id(" not in src


# ─────────────── confirm:LLM 确认→0.8 / 拒绝不挂 / 无引用不入 / 缓存 / 预算 ───────────────
_PDF_TEXT = "公司回复:公司800G光模块产品已向北美大客户批量供货,液冷相关暂无布局。"


def _wire_confirm(monkeypatch, *, records, candidates, pdf_text=_PDF_TEXT, budget=(True, None)):
    cap = {"upgrades": [], "updates": [], "prompts": []}

    def fake_fetch_all(sql, params):
        if "FROM ir_record" in sql:
            return records
        if "FROM a_share_mappings" in sql:
            return candidates
        raise AssertionError(sql[:80])

    monkeypatch.setattr(ir, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(ir, "_budget_allowed", lambda: budget)
    monkeypatch.setattr(ir, "_extract_pdf_body", lambda news: {"text": pdf_text, "status": "ok"})
    monkeypatch.setattr(ir, "execute", lambda sql, params: cap["updates"].append((sql, params)))

    def fake_upgrade(mapping_id, ref, tier):
        cap["upgrades"].append((mapping_id, ref, tier))
        return {"ok": True, "action": "upgraded", "strength": tier}

    monkeypatch.setattr(ir, "upgrade_relation_strength", fake_upgrade)
    return cap


def _record(ann_id="ann1", verdicts=None):
    return {"id": 1, "ts_code": "300308.SZ", "announcement_id": ann_id, "adjunct_url": "http://static.cninfo.com.cn/a.pdf", "llm_verdicts": verdicts}


_CANDS = [
    {"id": "光模块:高速光模块:300308.SZ", "topic": "光模块", "industry_chain_node": "高速光模块"},
    {"id": "液冷:液冷:300308.SZ", "topic": "液冷", "industry_chain_node": "液冷"},
]


def test_confirm_attaches_only_quoted_confirmations(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record()], candidates=_CANDS)

    def llm_call(prompt):
        cap["prompts"].append(prompt)
        return json.dumps(
            {
                "verdicts": [
                    {"mapping_id": "光模块:高速光模块:300308.SZ", "confirmed": True, "snippet": "800G光模块产品已向北美大客户批量供货"},
                    {"mapping_id": "液冷:液冷:300308.SZ", "confirmed": False, "snippet": None},  # 正文明说暂无布局
                ]
            },
            ensure_ascii=False,
        )

    out = ir.confirm_pending_ir_records(llm_call)
    assert out["confirmed_records"] == 1 and out["attached"] == 1 and out["rejected_records"] == 0
    mapping_id, ref, tier = cap["upgrades"][0]
    assert mapping_id == "光模块:高速光模块:300308.SZ" and tier == 0.8
    assert ref["kind"] == "ir_record" and ref["ref_id"] == "ir:ann1"
    assert ref["url"].endswith("a.pdf") and "批量供货" in ref["snippet"]
    assert "候选(JSON)" in cap["prompts"][0] and "300308.SZ" in cap["prompts"][0]  # 一 record 一 call 判全候选
    status_update = cap["updates"][-1]
    assert status_update[1]["status"] == "CONFIRMED"
    assert "光模块" in status_update[1]["verdicts"]  # llm_verdicts 缓存落库


def test_confirm_snippet_not_in_text_is_rejected(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record()], candidates=_CANDS[:1])
    llm_call = lambda p: json.dumps({"verdicts": [{"mapping_id": _CANDS[0]["id"], "confirmed": True, "snippet": "公司确认为英伟达独家供应商"}]}, ensure_ascii=False)  # noqa: E731
    out = ir.confirm_pending_ir_records(llm_call)
    assert out["attached"] == 0 and out["snippet_mismatch"] == 1 and out["rejected_records"] == 1  # 引用不实=无据不入(防幻觉)
    assert cap["upgrades"] == []
    assert json.loads(cap["updates"][-1][1]["verdicts"])[_CANDS[0]["id"]]["_reason"] == "snippet_not_in_text"


def test_confirm_verdict_cache_skips_llm(monkeypatch):
    cached = {_CANDS[0]["id"]: {"confirmed": True, "snippet": "800G光模块产品已向北美大客户批量供货"}, _CANDS[1]["id"]: {"confirmed": False, "snippet": None}}
    cap = _wire_confirm(monkeypatch, records=[_record(verdicts=cached)], candidates=_CANDS)
    out = ir.confirm_pending_ir_records(lambda p: (_ for _ in ()).throw(AssertionError("全缓存·不该调 LLM")))
    assert out["attached"] == 1 and cap["prompts"] == []  # llm_verdicts 缓存防重复花费


def test_confirm_no_candidates_and_pdf_fail_skipped(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record()], candidates=[])
    out = ir.confirm_pending_ir_records(lambda p: "")
    assert out["skipped_records"] == 1 and cap["updates"][-1][1]["status"] == "SKIPPED"
    cap2 = _wire_confirm(monkeypatch, records=[_record()], candidates=_CANDS, pdf_text="")
    out2 = ir.confirm_pending_ir_records(lambda p: "")
    assert out2["skipped_records"] == 1
    assert "pdf_extract_failed" in json.loads(cap2["updates"][-1][1]["verdicts"])["_reason"]  # 原因留痕不无限重试


def test_confirm_budget_stop_leaves_pending(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record(), _record("ann2")], candidates=_CANDS, budget=(False, "per_feature_day exceeded"))
    out = ir.confirm_pending_ir_records(lambda p: "")
    assert out["processed"] == 0 and out["degraded"] is True and cap["updates"] == []  # 剩余留 PENDING 下轮续
    assert "per_feature_day" in out["degrade_reasons"][0]["reason"]


def test_confirm_no_profile_honest_skip(monkeypatch):
    monkeypatch.setattr(ir, "_default_llm_call", lambda: None)
    out = ir.confirm_pending_ir_records(None)
    assert out["skipped"] is True and out["reason"] == "no llm profile"


def test_llm_error_and_parse_fail_keep_pending(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record()], candidates=_CANDS)
    out = ir.confirm_pending_ir_records(lambda p: (_ for _ in ()).throw(RuntimeError("llm down")))
    assert out["degraded"] is True and cap["updates"] == []  # 留 PENDING(不写状态)·下轮续
    cap2 = _wire_confirm(monkeypatch, records=[_record()], candidates=_CANDS)
    out2 = ir.confirm_pending_ir_records(lambda p: "not a json")
    assert out2["degraded"] is True and cap2["updates"] == []


def test_default_llm_call_routes_via_chat(monkeypatch):
    # 补路由:走 llm_service.chat(task_type=ir_record_confirm·DeepSeek 经 override)·删原生 LLMClient
    import src.services.llm.llm_service as ls
    import src.services.ops.config_service as config_service

    monkeypatch.setattr(config_service, "get_llm_runtime_profile", lambda uid, pid=None: {"model": "m"})
    cap: dict = {}

    def fake_chat(payload):
        cap["payload"] = payload
        return {"content": '{"verdicts":[]}'}

    monkeypatch.setattr(ls, "chat", fake_chat)
    call = ir._default_llm_call()
    assert call("测试 prompt") == '{"verdicts":[]}'
    assert cap["payload"].task_type == "ir_record_confirm"  # override 键对上
    assert "记录表" in cap["payload"].system  # system 走 payload 覆盖模板
    monkeypatch.setattr(ls, "chat", lambda payload: {"llm_degraded": True, "degraded_reason": "budget"})
    with pytest.raises(ir.ConfirmBudgetStop):
        ir._default_llm_call()("x")  # llm_degraded → 抛停轮
    assert "LLMClient" not in inspect.getsource(ir)  # 原生客户端已删


# ─────────────── 迁移 088 + 调度接线 ───────────────
def test_migration_088_shape():
    src = (_REPO_ROOT / "alembic/versions/20260708_088_ir_record.py").read_text(encoding="utf-8")
    for frag in (
        "CREATE TABLE IF NOT EXISTS ir_record",
        "announcement_id VARCHAR(160) NOT NULL",
        "UNIQUE (announcement_id)",  # 裁定 A 案
        "confirm_status  VARCHAR(20) NOT NULL DEFAULT 'PENDING'",
        "llm_verdicts    JSONB",
        "idx_ir_record_ts_ann",
        'down_revision = "20260707_087"',
    ):
        assert frag in src


def test_job_wiring_saturday_2130():
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert 'name="ir_record_scan"' in jobs_src
    block = jobs_src.split('name="ir_record_scan"', 1)[1][:600]
    assert "cron_hour=21" in block and "cron_minute=30" in block and "cron_weekdays=(5,)" in block
    assert "SZ+BJ" in block  # coverage 声明(沪市 v1 诚实空缺)
