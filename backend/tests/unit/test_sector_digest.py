"""K-5 盘前简报 sector_digests(五钉·mocked LLM·无网无库)。

覆盖 DoD:sector_hint 分组 + N≥3 门槛 / 交易日历窗口(上一交易日 15:00·非自然 24h)/
5.5 批合成(一次 call 带全 sector·不进 TASK_PROVIDER_OVERRIDE)/ cites 硬校验(幻觉 id/
空 cites 整条丢·LLM 编造 sector 丢)/ sections JSON 存 + 端点投影(normalize 前抽)/
空数组降级 + degraded 信号(LLM 失败≠真无新闻)。
"""
from __future__ import annotations

import inspect
import json
from datetime import date, datetime
from pathlib import Path

import pytest

import src.services.report.sector_digest_service as sds
import src.workflows.premarket_workflow as pw
from src.services.account.account_report_service import _sector_digests_from_sections, _structure_report_detail

pytestmark = pytest.mark.unit


# ─────────────── 钉③ 窗口(交易日历口径) ───────────────

def test_window_start_previous_trade_date_1500(monkeypatch):
    # 周一早跑:上一交易日=上周五 → 窗口起点=周五 15:00(自动覆盖周末·零特判)
    monkeypatch.setattr(sds, "previous_trade_date", lambda today: date(2026, 7, 3))
    assert sds._window_start(datetime(2026, 7, 6, 8, 30)) == datetime(2026, 7, 3, 15, 0)


def test_previous_trade_date_query_shape():
    src = inspect.getsource(sds.previous_trade_date)
    assert "FROM trade_calendar" in src and "cal_date < :today" in src  # 严格上一交易日(非自然 24h)
    assert "is_open" in src


def test_calendar_missing_is_degraded_not_silent(monkeypatch):
    monkeypatch.setattr(sds, "previous_trade_date", lambda today: None)
    out = sds.build_sector_digests(lambda p: "{}")
    assert out["sector_digests"] == [] and out["degraded"] is True
    assert out["degrade_reasons"][0]["stage"] == "calendar"


# ─────────────── 钉①③ 分组 + N≥3 门槛 ───────────────

def _news(news_id, sector, title="t"):
    return {"id": news_id, "title": title, "summary": "s", "sector_hint": sector}


def _wire(monkeypatch, rows):
    monkeypatch.setattr(sds, "previous_trade_date", lambda today: date(2026, 7, 3))
    monkeypatch.setattr(sds, "_load_sector_news", lambda ws: rows)


def test_sector_threshold_n3(monkeypatch):
    rows = [_news(1, "ai"), _news(2, "ai"), _news(3, "ai"), _news(4, "semi"), _news(5, "semi")]
    _wire(monkeypatch, rows)
    prompts: list[str] = []

    def llm(prompt):
        prompts.append(prompt)
        return json.dumps({"sectors": [{"sector": "ai", "points": [{"text": "p", "cites": [1]}]}]})

    out = sds.build_sector_digests(llm)
    assert out["stats"]["sectors_qualified"] == ["ai"]  # semi N=2 <3 不出(正常空非降级)
    assert out["stats"]["sectors_below_threshold"] == ["semi"]
    assert len(prompts) == 1 and '"semi"' not in prompts[0]  # 不达标 sector 不进 LLM 输入


def test_no_qualified_sectors_full_insufficient_not_degraded(monkeypatch):
    # 覆盖重构:真无达标语料 ≠ 隐形——12 条全 insufficient_news(结构 12/12 可见)·非 degraded
    _wire(monkeypatch, [_news(1, "ai")])
    out = sds.build_sector_digests(lambda p: (_ for _ in ()).throw(AssertionError("不该调 LLM")))
    assert out["degraded"] is False  # 真无料 ≠ degraded
    assert len(out["sector_digests"]) == 12
    assert all(d["status"] == sds.STATUS_INSUFFICIENT for d in out["sector_digests"])
    assert out["structural_coverage"] == {"covered": 12, "total": 12}
    assert out["evidence_backed_coverage"] == {"covered": 0, "total": 12}


# ─────────────── 钉② 5.5 批合成 + 不进 override ───────────────

def test_batch_synthesis_single_call_all_sectors(monkeypatch):
    rows = [_news(i, "ai") for i in range(3)] + [_news(10 + i, "semi") for i in range(3)]
    _wire(monkeypatch, rows)
    prompts: list[str] = []

    def llm(prompt):
        prompts.append(prompt)
        # 齐全回复(每达标赛道有条目·semi 显式弃权空数组)→ 无 missing 不触发补问
        return json.dumps({"sectors": [
            {"sector": "ai", "points": [{"text": "p", "cites": [0]}]},
            {"sector": "semi", "points": []},
        ]})

    sds.build_sector_digests(llm)
    assert len(prompts) == 1  # 批合成:首轮一次 call 带全部达标 sector(齐全不补问)
    assert '"ai"' in prompts[0] and '"semi"' in prompts[0]


def test_task_type_routes_via_deepseek_report_override():
    # REPORT-LINE-SWITCH(096cdac·2026-07-15):反转旧「报告线保 5.5 不进 override」——
    # sector_digest 走 DeepSeek v4-pro override(闭集 6 键测另守)。
    import src.services.llm.llm_service as ls

    assert sds.TASK_TYPE == "sector_digest"
    assert sds.TASK_TYPE in ls.TASK_PROVIDER_OVERRIDE
    assert ls.TASK_PROVIDER_OVERRIDE[sds.TASK_TYPE]["model_default"] == "deepseek-v4-pro"
    assert "task_type=TASK_TYPE" in inspect.getsource(sds._default_llm_call)


# ─────────────── 钉③ cites 硬校验(确定性·LLM 后) ───────────────

def test_cites_hard_validation_drops_hallucinated_and_empty(monkeypatch):
    rows = [_news(1, "ai"), _news(2, "ai"), _news(3, "ai")]
    _wire(monkeypatch, rows)
    reply = json.dumps({"sectors": [
        {"sector": "ai", "points": [
            {"text": "真溯源", "cites": [1, 2]},
            {"text": "幻觉id", "cites": [1, 999]},  # 999 ∉ 输入集 → 整条丢
            {"text": "空cites", "cites": []},  # 无据不入 → 丢
        ]},
        {"sector": "编造赛道", "points": [{"text": "x", "cites": [1]}]},  # 输入集外 sector → 丢
    ]})
    out = sds.build_sector_digests(lambda p: reply)
    by_sector = {d["sector"]: d for d in out["sector_digests"]}
    assert by_sector["ai"]["status"] == sds.STATUS_READY
    assert by_sector["ai"]["points"] == [{"text": "真溯源", "cites": [1, 2]}]
    assert "编造赛道" not in by_sector  # 输入集外 sector 仍整条丢(结构集只认 12 keys)
    assert out["degraded"] is False


def test_all_points_dropped_becomes_invalid_citations_status(monkeypatch):
    # 覆盖重构④:cites 硬门保留但丢弃转状态——赛道不凭空消失
    rows = [_news(1, "ai"), _news(2, "ai"), _news(3, "ai")]
    _wire(monkeypatch, rows)
    reply = json.dumps({"sectors": [{"sector": "ai", "points": [{"text": "全幻觉", "cites": [777]}]}]})
    out = sds.build_sector_digests(lambda p: reply)
    by_sector = {d["sector"]: d for d in out["sector_digests"]}
    assert by_sector["ai"]["status"] == sds.STATUS_INVALID_CITATIONS
    assert by_sector["ai"]["points"] == []
    assert out["evidence_backed_coverage"]["covered"] == 0


# ─────────────── 钉⑤ 诚实降级 ───────────────

def test_llm_failure_empty_but_degraded(monkeypatch):
    rows = [_news(1, "ai"), _news(2, "ai"), _news(3, "ai")]
    _wire(monkeypatch, rows)
    out = sds.build_sector_digests(lambda p: (_ for _ in ()).throw(RuntimeError("timeout")))
    assert out["sector_digests"] == [] and out["degraded"] is True
    assert out["degrade_reasons"][0]["stage"] == "llm"
    out2 = sds.build_sector_digests(lambda p: "not json at all")
    assert out2["sector_digests"] == [] and out2["degraded"] is True
    assert out2["degrade_reasons"][0]["stage"] == "parse"


# ─────────────── 钉④ workflow 接线 + sections 存 + 端点投影 ───────────────

def test_workflow_node_position_and_skip_llm():
    names = [name for name, _ in pw.PREMARKET_NODES]
    assert names.index("SectorDigestNode") < names.index("GenerateReportNode")  # fetch 后·报告前
    state = {"skip_llm": True}
    out = pw.build_sector_digest_node(state)
    assert out["sector_digests"] == [] and out["sector_digest_meta"]["skipped"] is True


def test_node_failure_does_not_break_premarket(monkeypatch):
    import src.services.report.sector_digest_service as service_mod

    monkeypatch.setattr(service_mod, "build_sector_digests", lambda **kw: (_ for _ in ()).throw(RuntimeError("db down")))
    state = pw.build_sector_digest_node({})
    assert state["sector_digests"] == [] and state["sector_digest_meta"]["degraded"] is True


def test_persist_writes_sections_json(monkeypatch):
    captured: dict = {}

    def fake_save_report(**kw):
        captured.update(kw)
        return {"id": 1, "title": kw.get("title")}

    monkeypatch.setattr(pw, "save_report", fake_save_report)
    monkeypatch.setattr(pw, "_premarket_quality_gate", lambda as_of: {"grade": "A"})
    state = {
        "portfolio": {"name": "p"},
        "trade_date": "2026-07-06",
        "sector_digests": [{"sector": "ai", "points": [{"text": "t", "cites": [1]}]}],
        "sector_digest_meta": {"degraded": False, "degrade_reasons": []},
    }
    pw.persist_report_node(state)
    sections = captured["sections"]
    assert sections[0]["key"] == "sector_digests"
    assert sections[0]["digests"] == [{"sector": "ai", "points": [{"text": "t", "cites": [1]}]}]
    assert sections[0]["degraded"] is False  # degraded 信号随存(运维分两种空)


def test_report_detail_projects_digests_before_normalize():
    # normalize 按 STOCK_REPORT_SECTION_TEMPLATES 重排会吞非模板 section——投影必须 normalize 前抽
    raw_sections = [{"key": "sector_digests", "title": "赛道要点",
                     "digests": [{"sector": "ai", "points": [{"text": "t", "cites": [1]}]}]}]
    record = _structure_report_detail({"sections": json.dumps(raw_sections), "citations": None, "missing_sections": None})
    assert record["sector_digests"] == [{"sector": "ai", "points": [{"text": "t", "cites": [1]}]}]
    assert all(s.get("key") != "sector_digests" for s in record["sections"])  # normalize 后确实被吞(投影已保住)
    # 无该 section(存量/非 premarket 报告)→ 不加键;premarket 端点层 setdefault 空数组
    legacy = _structure_report_detail({"sections": None, "citations": None, "missing_sections": None})
    assert "sector_digests" not in legacy
    assert "sector_digests_meta" not in legacy  # H3-1:meta 同不背键
    # 坏形状容错(H3-1 tuple + SECTOR-DIGEST-COVERAGE 五键 meta·存量缺省=按现状描述)
    assert _sector_digests_from_sections([{"key": "sector_digests", "digests": "bad"}]) == (
        [],
        {
            "degraded": False,
            "degrade_reasons": [],
            "structural_coverage": {"covered": 0, "total": 12},
            "evidence_backed_coverage": {"covered": 0, "total": 12},
            "llm_omitted": 0,
        },
    )


def test_premarket_latest_endpoint_defaults_empty_array():
    src = (Path(__file__).resolve().parents[2] / "src/api/operations_routes.py").read_text(encoding="utf-8")
    anchor = src.index("premarket/latest")
    window = src[anchor : anchor + 1400]  # 覆盖重构后 setdefault 段变长·窗口同步扩
    assert 'setdefault("sector_digests", [])' in window  # 契约:响应恒有该键
    assert '"structural_coverage"' in window and '"llm_omitted"' in window  # meta 五键 setdefault 恒有


# ─────────────── SECTOR-DIGEST-COVERAGE 覆盖重构(五态/补问/双覆盖率) ───────────────

def test_no_actionable_signal_when_model_abstains(monkeypatch):
    rows = [_news(1, "ai"), _news(2, "ai"), _news(3, "ai")]
    _wire(monkeypatch, rows)
    reply = json.dumps({"sectors": [{"sector": "ai", "points": []}]})  # 显式弃权
    out = sds.build_sector_digests(lambda p: reply)
    by_sector = {d["sector"]: d for d in out["sector_digests"]}
    assert by_sector["ai"]["status"] == sds.STATUS_NO_SIGNAL  # 弃权≠遗漏(abstain 造不了假)
    assert out["llm_omitted"] == 0


def test_followup_round_fills_missing_sector(monkeypatch):
    rows = [_news(i, "ai") for i in range(3)] + [_news(10 + i, "semi") for i in range(3)]
    _wire(monkeypatch, rows)
    prompts: list[str] = []

    def llm(prompt):
        prompts.append(prompt)
        if len(prompts) == 1:
            return json.dumps({"sectors": [{"sector": "ai", "points": [{"text": "p", "cites": [0]}]}]})  # 漏 semi
        return json.dumps({"sectors": [{"sector": "semi", "points": [{"text": "q", "cites": [10]}]}]})

    out = sds.build_sector_digests(llm)
    assert len(prompts) == 2  # 补问一轮(仅缺失赛道)
    assert '"semi"' in prompts[1] and '"ai"' not in prompts[1]  # 只喂缺失赛道的同证据
    by_sector = {d["sector"]: d for d in out["sector_digests"]}
    assert by_sector["semi"]["status"] == sds.STATUS_READY
    assert out["llm_omitted"] == 0
    assert out["evidence_backed_coverage"] == {"covered": 2, "total": 12}


def test_followup_still_missing_becomes_llm_omitted_no_recursion(monkeypatch):
    rows = [_news(i, "ai") for i in range(3)] + [_news(10 + i, "semi") for i in range(3)]
    _wire(monkeypatch, rows)
    prompts: list[str] = []

    def llm(prompt):
        prompts.append(prompt)
        return json.dumps({"sectors": [{"sector": "ai", "points": [{"text": "p", "cites": [0]}]}]})  # 两轮都不返 semi

    out = sds.build_sector_digests(llm)
    assert len(prompts) == 2  # ★补问上限一轮·仍缺不递归
    by_sector = {d["sector"]: d for d in out["sector_digests"]}
    assert by_sector["semi"]["status"] == sds.STATUS_LLM_OMITTED  # 质量哨兵定态
    assert out["llm_omitted"] == 1
    assert out["degraded"] is False  # 首轮主产出在·不翻整体 degraded


def test_followup_llm_failure_leaves_omitted_and_reason(monkeypatch):
    rows = [_news(i, "ai") for i in range(3)] + [_news(10 + i, "semi") for i in range(3)]
    _wire(monkeypatch, rows)
    calls = {"n": 0}

    def llm(prompt):
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps({"sectors": [{"sector": "ai", "points": [{"text": "p", "cites": [0]}]}]})
        raise RuntimeError("followup down")

    out = sds.build_sector_digests(llm)
    by_sector = {d["sector"]: d for d in out["sector_digests"]}
    assert by_sector["semi"]["status"] == sds.STATUS_LLM_OMITTED
    assert out["degraded"] is False  # 增量失败不毁首轮
    assert any(r["stage"] == "followup_llm" for r in out["degrade_reasons"])  # 留痕不静默


def test_structural_coverage_always_twelve(monkeypatch):
    rows = [_news(1, "ai"), _news(2, "ai"), _news(3, "ai")]
    _wire(monkeypatch, rows)
    reply = json.dumps({"sectors": [{"sector": "ai", "points": [{"text": "p", "cites": [1]}]}]})
    out = sds.build_sector_digests(lambda p: reply)
    assert len(out["sector_digests"]) == 12  # 每结构赛道恒一条
    assert out["structural_coverage"] == {"covered": 12, "total": 12}
    assert out["evidence_backed_coverage"] == {"covered": 1, "total": 12}  # =ready 数·不设硬目标
    assert {d["sector"] for d in out["sector_digests"]} == set(sds.STRUCTURAL_SECTORS)
    statuses = {d["sector"]: d["status"] for d in out["sector_digests"]}
    assert statuses["ai"] == sds.STATUS_READY
    assert all(v == sds.STATUS_INSUFFICIENT for k, v in statuses.items() if k != "ai")


def test_prompt_does_not_force_twelve_sectors():
    # ★DE-FAB 禁逼补造:不得出现「必须输出 12 赛道」类指令;弃权=空数组显式合法
    assert "必须输出 12" not in sds._SYSTEM_PROMPT and "必须 12" not in sds._SYSTEM_PROMPT
    assert "空数组" in sds._SYSTEM_PROMPT and "诚实弃权" in sds._SYSTEM_PROMPT
    assert "禁止为凑数编造" in sds._SYSTEM_PROMPT


def test_structural_sectors_match_rss_config():
    # 对账哨兵:结构集常量与 data/rss_track_sources.json industries 防漂移
    cfg = json.loads((Path(__file__).resolve().parents[2] / "data/rss_track_sources.json").read_text(encoding="utf-8"))
    assert list(sds.STRUCTURAL_SECTORS) == [i["key"] for i in cfg["industries"]]


def test_balanced_fetch_partitions_by_sector():
    src = inspect.getsource(sds._load_sector_news)
    assert "PARTITION BY sector_hint" in src  # 覆盖重构①:均衡取数(替全局最新 500)
    assert ":per_sector" in src and "LIMIT :limit" not in src
