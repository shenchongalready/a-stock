"""C-1d 互动易 · 步1 form 体(非 JSON)/步2 query-string+body 空/毫秒 pubDate/.SZ gate/
分页停止+兜底(total 不作边界)/幂等 B 案(hash(main)·答复到达 DO UPDATE 重置 PENDING)/
confirm 全谱(确认→0.8·拒·snippet 硬门·全缓存零 call·预算停轮·无答复 SKIPPED·无 profile skip)/
task+job 接线。mocked·无网无真库(089 apply+真拉+pubDate 稳定性承重 gate 归 Codex)。"""
from __future__ import annotations

import hashlib
import inspect
import json
from pathlib import Path

import pytest

import src.services.ops.investor_qa_service as qa

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── 2-step fetcher:步1 form 体 / 步2 query-string+body 空 ───────────────
class _FakeResponse:
    def __init__(self, payload):
        self.content = json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _wire_http(monkeypatch, *, keyboard, pages):
    """keyboard: 步1 payload;pages: [步2 payload,...] 依次返回;捕获全部请求。"""
    calls: list = []

    class FakeClient:
        def request(self, method, url, *, data=None, headers=None, timeout=None, **kw):
            calls.append({"method": method, "url": url, "data": data, "headers": headers})
            if "queryKeyboardInfo" in url:
                return _FakeResponse(keyboard)
            if "company/question" in url:
                page_no = len([c for c in calls if "company/question" in c["url"]])
                return _FakeResponse(pages[page_no - 1])
            raise AssertionError(url)

    monkeypatch.setattr(qa, "get_shared_http_client", lambda: FakeClient())
    monkeypatch.setattr(qa, "_irm_throttle", lambda: None)
    return calls


def test_step1_form_urlencoded_not_json(monkeypatch):
    calls = _wire_http(monkeypatch, keyboard={"data": [{"secid": "9900012723"}]}, pages=[])
    assert qa._resolve_org_id("000001") == "9900012723"
    call = calls[0]
    assert call["method"] == "POST" and call["data"] == b"keyWord=000001"  # form 体·非 JSON(JSON 返 HTML)
    assert "x-www-form-urlencoded" in call["headers"]["Content-Type"]
    assert not call["data"].startswith(b"{")


def test_step2_params_in_query_string_body_empty(monkeypatch):
    calls = _wire_http(monkeypatch, keyboard={}, pages=[{"rows": [], "total": 0}])
    qa._fetch_question_page("000001", "9900012723", page=2, start_day="2026-06-01", end_day="2026-07-08")
    call = calls[0]
    assert call["data"] == b""  # body 留空(否则 400·契约)
    url = call["url"]
    for frag in ("stockcode=000001", "orgId=9900012723", "pageSize=30", "pageNum=2", "startDay=2026-06-01", "endDay=2026-07-08"):
        assert frag in url  # 参数全 query string


# ─────────────── 幂等 B 案 + 毫秒 pubDate ───────────────
def _qa_row(main="贵司是否供货?", attached="是,已批量供货", pub=1751871600000):
    return {"mainContent": main, "attachedContent": attached, "attachedAuthor": "董秘", "pubDate": pub}


def test_ingest_b_case_hash_main_only_and_answer_update(monkeypatch):
    cap: list = []
    monkeypatch.setattr(qa, "fetch_all", lambda sql, params: cap.append((sql, params)) or [{"inserted": True}])
    out = qa._ingest_qa_row("000001.SZ", "org1", _qa_row())
    assert out == "inserted"
    sql, params = cap[0]
    assert params["content_hash"] == hashlib.sha256("贵司是否供货?".encode()).hexdigest()  # B 案:hash 只算 main
    assert params["pub_date"].startswith("2025-07-07")  # 毫秒 pubDate 1751871600000 解析(复用 cninfo _parse_date)
    assert "ON CONFLICT (ts_code, pub_date, content_hash) DO UPDATE" in sql
    assert "confirm_status = 'PENDING'" in sql  # 答复到达重置 PENDING 重新确认
    assert "investor_qa.attached_content IS NULL" in sql and "EXCLUDED.attached_content IS NOT NULL" in sql
    assert "RETURNING (xmax = 0) AS inserted" in sql  # 计数诚实(C-1c-ii-FIX 同精神)
    # 同 main 不同 attached → hash 不变(答复更新原行而非并存两行)
    cap.clear()
    monkeypatch.setattr(qa, "fetch_all", lambda sql, params: cap.append((sql, params)) or [{"inserted": False}])
    assert qa._ingest_qa_row("000001.SZ", "org1", _qa_row(attached="补充回复")) == "answer_updated"
    assert cap[0][1]["content_hash"] == hashlib.sha256("贵司是否供货?".encode()).hexdigest()


def test_ingest_duplicate_and_defab_skips(monkeypatch):
    monkeypatch.setattr(qa, "fetch_all", lambda sql, params: [])  # conflict 且 WHERE 不满足 → 无返回行
    assert qa._ingest_qa_row("000001.SZ", "org1", _qa_row()) == "duplicate"
    assert qa._ingest_qa_row("000001.SZ", "org1", _qa_row(main="")) == "empty"  # 缺提问诚实丢
    assert qa._ingest_qa_row("000001.SZ", "org1", _qa_row(pub=None)) == "no_date"


# ─────────────── sync:.SZ gate / 分页停止 / 失败隔离 ───────────────
def _wire_sync(monkeypatch, *, pages_by_code, org_cached=None):
    cap = {"question_calls": [], "ingests": []}
    monkeypatch.setattr(qa, "_cached_org_id", lambda code: (org_cached or {}).get(code))
    monkeypatch.setattr(qa, "_resolve_org_id", lambda short: f"org-{short}")
    monkeypatch.setattr(qa, "_start_day", lambda code: "2026-06-01")

    def fake_page(short_code, org_id, *, page, start_day, end_day):
        cap["question_calls"].append((short_code, page))
        return pages_by_code[short_code][page - 1]

    monkeypatch.setattr(qa, "_fetch_question_page", fake_page)
    monkeypatch.setattr(qa, "_ingest_qa_row", lambda code, org, row: cap["ingests"].append((code, row)) or "inserted")
    import src.services.data_sync.data_source_health_service as hs

    monkeypatch.setattr(hs, "record_source_health", lambda **kw: cap.setdefault("health", []).append(kw))
    return cap


def test_sync_sz_gate_explicit_codes(monkeypatch):
    cap = _wire_sync(monkeypatch, pages_by_code={"000001": [{"rows": [_qa_row()], "total": 1}]})
    out = qa.sync_investor_qa(["600519.SH", "920008.BJ", "000001.SZ"])  # 沪/北不打步2(探针:secid 存在≠覆盖)
    assert out["codes"] == 1 and {c for c, _ in cap["question_calls"]} == {"000001"}
    assert out["inserted"] == 1


def test_sync_universe_sql_sz_only(monkeypatch):
    cap: list = []
    monkeypatch.setattr(qa, "fetch_all", lambda sql, params: cap.append(sql) or [])
    qa._sz_universe()
    assert "ts_code LIKE '%.SZ'" in cap[0] and "status IN ('ACTIVE', 'PROPOSED')" in cap[0]


def test_sync_pagination_stops_short_page_total_not_boundary(monkeypatch):
    full_page = {"rows": [_qa_row(main=f"q{i}") for i in range(30)], "total": 999}  # total 谎报不理
    short_page = {"rows": [_qa_row(main="tail")], "total": 999}
    cap = _wire_sync(monkeypatch, pages_by_code={"000001": [full_page, short_page]})
    out = qa.sync_investor_qa(["000001.SZ"])
    assert [p for _, p in cap["question_calls"]] == [1, 2]  # 满页翻·短页停
    assert out["fetched_rows"] == 31
    sync_code = "\n".join(line.split("#")[0] for line in inspect.getsource(qa.sync_investor_qa).splitlines())
    assert "total" not in sync_code.replace("progress_total", "").replace("fetched_rows", "")  # total 不作边界


def test_sync_org_cache_and_failure_isolation(monkeypatch):
    cap = _wire_sync(
        monkeypatch,
        pages_by_code={"000002": [{"rows": [_qa_row()], "total": 1}]},
        org_cached={"000002.SZ": "org-cached"},
    )
    resolve_calls: list = []
    monkeypatch.setattr(qa, "_resolve_org_id", lambda short: resolve_calls.append(short) or None)
    out = qa.sync_investor_qa(["000001.SZ", "000002.SZ"])  # 000001 解析不到 org → 跳过;000002 走缓存
    assert out["skipped_no_org"] == 1 and out["inserted"] == 1
    assert resolve_calls == ["000001"]  # 缓存命中不再打步1(每票一次)


def test_sync_cancel_checkpoint(monkeypatch):
    cap = _wire_sync(monkeypatch, pages_by_code={"000001": [{"rows": [], "total": 0}]})
    out = qa.sync_investor_qa(["000001.SZ", "000002.SZ"], cancel_check=lambda: True)
    assert out["cancelled"] is True and cap["question_calls"] == []  # 增量锚在·下轮续拉


# ─────────────── confirm(仿 C-1c-ii·无 PDF·确认文本=attached_content) ───────────────
def _record(rid=7, answer="公司800G光模块已向北美客户批量供货", verdicts=None):
    return {"id": rid, "ts_code": "300308.SZ", "main_content": "是否供货?", "attached_content": answer, "llm_verdicts": verdicts}


_CANDS = [
    {"id": "光模块:高速光模块:300308.SZ", "topic": "光模块", "industry_chain_node": "高速光模块"},
    {"id": "液冷:液冷:300308.SZ", "topic": "液冷", "industry_chain_node": "液冷"},
]


def _wire_confirm(monkeypatch, *, records, candidates=_CANDS, budget=(True, None)):
    cap = {"upgrades": [], "updates": [], "prompts": []}

    def fake_fetch_all(sql, params):
        if "FROM investor_qa" in sql:
            return records
        if "FROM a_share_mappings" in sql:
            return candidates
        raise AssertionError(sql[:80])

    monkeypatch.setattr(qa, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(qa, "_budget_allowed", lambda: budget)
    monkeypatch.setattr(qa, "execute", lambda sql, params: cap["updates"].append((sql, params)))
    monkeypatch.setattr(qa, "upgrade_relation_strength", lambda mid, ref, tier: cap["upgrades"].append((mid, ref, tier)) or {"ok": True, "action": "upgraded"})
    return cap


def test_confirm_attaches_quoted_only(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record()])

    def llm_call(prompt):
        cap["prompts"].append(prompt)
        return json.dumps({"verdicts": [
            {"mapping_id": _CANDS[0]["id"], "confirmed": True, "snippet": "800G光模块已向北美客户批量供货"},
            {"mapping_id": _CANDS[1]["id"], "confirmed": False, "snippet": None},
        ]}, ensure_ascii=False)

    out = qa.confirm_pending_investor_qa(llm_call)
    assert out["confirmed_records"] == 1 and out["attached"] == 1
    mid, ref, tier = cap["upgrades"][0]
    assert mid == _CANDS[0]["id"] and tier == 0.8
    assert ref["kind"] == "investor_qa" and ref["ref_id"] == "qa:7" and ref["url"] is None  # 上线真相 kind·自增 id·url null
    assert "公司回复(判定依据)" in cap["prompts"][0] and "仅上下文" in cap["prompts"][0]  # 提问零效力·判定只认回复
    assert cap["updates"][-1][1]["status"] == "CONFIRMED"


def test_confirm_snippet_must_be_in_answer(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record()], candidates=_CANDS[:1])
    llm_call = lambda p: json.dumps({"verdicts": [{"mapping_id": _CANDS[0]["id"], "confirmed": True, "snippet": "确认为独家供应商"}]}, ensure_ascii=False)  # noqa: E731
    out = qa.confirm_pending_investor_qa(llm_call)
    assert out["attached"] == 0 and out["snippet_mismatch"] == 1 and out["rejected_records"] == 1  # 硬门:逐字在回复内
    assert json.loads(cap["updates"][-1][1]["verdicts"])[_CANDS[0]["id"]]["_reason"] == "snippet_not_in_answer"


def test_confirm_no_answer_skipped(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record(answer="")])
    out = qa.confirm_pending_investor_qa(lambda p: (_ for _ in ()).throw(AssertionError("未答复不该调 LLM")))
    assert out["skipped_records"] == 1 and cap["updates"][-1][1]["status"] == "SKIPPED"
    assert json.loads(cap["updates"][-1][1]["verdicts"])["_reason"] == "no_answer"  # B 案:答复到达 fetch 侧重置 PENDING


def test_confirm_cache_skips_llm_and_budget_stop(monkeypatch):
    cached = {_CANDS[0]["id"]: {"confirmed": True, "snippet": "800G光模块已向北美客户批量供货"}, _CANDS[1]["id"]: {"confirmed": False, "snippet": None}}
    cap = _wire_confirm(monkeypatch, records=[_record(verdicts=cached)])
    out = qa.confirm_pending_investor_qa(lambda p: (_ for _ in ()).throw(AssertionError("全缓存零 call")))
    assert out["attached"] == 1 and cap["prompts"] == []  # llm_verdicts 缓存防重复花费
    cap2 = _wire_confirm(monkeypatch, records=[_record()], budget=(False, "per_feature_day exceeded"))
    out2 = qa.confirm_pending_investor_qa(lambda p: "")
    assert out2["processed"] == 0 and out2["degraded"] is True and cap2["updates"] == []  # 停轮留 PENDING


def test_confirm_no_profile_and_llm_error(monkeypatch):
    monkeypatch.setattr(qa, "_default_llm_call", lambda: None)
    assert qa.confirm_pending_investor_qa(None)["skipped"] is True  # 诚实 skip
    cap = _wire_confirm(monkeypatch, records=[_record()])
    out = qa.confirm_pending_investor_qa(lambda p: (_ for _ in ()).throw(RuntimeError("llm down")))
    assert out["degraded"] is True and cap["updates"] == []  # 留 PENDING 下轮续


def test_default_llm_call_routes_via_chat(monkeypatch):
    # 补路由:走 llm_service.chat(task_type=investor_qa_confirm·DeepSeek 经 override)·删原生 LLMClient
    import src.services.llm.llm_service as ls
    import src.services.ops.config_service as config_service

    monkeypatch.setattr(config_service, "get_llm_runtime_profile", lambda uid, pid=None: {"model": "m"})
    cap: dict = {}

    def fake_chat(payload):
        cap["payload"] = payload
        return {"content": '{"verdicts":[]}'}

    monkeypatch.setattr(ls, "chat", fake_chat)
    call = qa._default_llm_call()
    assert call("测试 prompt") == '{"verdicts":[]}'
    assert cap["payload"].task_type == "investor_qa_confirm"  # override 键对上
    assert "互动易" in cap["payload"].system  # system 走 payload 覆盖模板
    monkeypatch.setattr(ls, "chat", lambda payload: {"llm_degraded": True, "degraded_reason": "budget"})
    with pytest.raises(qa.ConfirmBudgetStop):
        qa._default_llm_call()("x")  # llm_degraded → 抛停轮
    assert "LLMClient" not in inspect.getsource(qa)  # 原生客户端已删


def test_confirm_budget_stop_exception_breaks_loop(monkeypatch):
    cap = _wire_confirm(monkeypatch, records=[_record(rid=1), _record(rid=2)])
    calls = {"n": 0}

    def llm_call(prompt):
        calls["n"] += 1
        raise qa.ConfirmBudgetStop("budget exceeded mid-run")

    out = qa.confirm_pending_investor_qa(llm_call)
    assert calls["n"] == 1 and out["degraded"] is True  # 停轮:第二条不再调(区别于 llm error continue)
    assert cap["updates"] == []  # 两条都留 PENDING


# ─────────────── 迁移 089 + task/job 接线 ───────────────
def test_migration_089_shape():
    src = (_REPO_ROOT / "alembic/versions/20260708_089_investor_qa_confirm.py").read_text(encoding="utf-8")
    assert "ADD COLUMN IF NOT EXISTS confirm_status VARCHAR(20) NOT NULL DEFAULT 'PENDING'" in src
    assert "ADD COLUMN IF NOT EXISTS llm_verdicts JSONB" in src
    assert 'down_revision = "20260708_088"' in src


def test_task_and_job_wiring():
    news_src = (_REPO_ROOT / "src/services/task_handler_parts/news.py").read_text(encoding="utf-8")
    assert '@register_task("news.investor_qa_sync")' in news_src
    assert "_news_investor_qa_sync_task" in news_src.split("__all__")[1]  # 冻结快照同步(A-1 坑)
    jobs_src = (_REPO_ROOT / "src/schedulers/jobs.py").read_text(encoding="utf-8")
    assert 'name="investor_qa_scan"' in jobs_src and 'task_type="news.investor_qa_sync"' in jobs_src
    block = jobs_src.split('name="investor_qa_scan"', 1)[1][:600]
    assert "cron_hour=20" in block and "cron_minute=30" in block and "cron_weekdays=(5,)" in block  # 周六 20:30
    assert "SZSE" in block  # coverage 声明(沪市空缺)
