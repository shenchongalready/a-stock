"""PREMARKET-DATE-SEMANTICS(2026-07-16·数据诚实红线):盘前简报日期口径三分——
report_date(报告服务日)/market_data_as_of(最新已收盘交易日)/news_cutoff_at(新闻截至)。
report 136 实锤:07-15 昨收被写成「今日强势」·热榜抓取日冒充行情日·质量门拿报告日查数据
=假 DEGRADED。无真库(日历/库/LLM 全桩)。"""
from __future__ import annotations

from datetime import date, datetime

import pytest

import src.services.data_sync.data_freshness as freshness
import src.services.data_sync.data_quality_gate_service as gate
import src.services.providers.ths_hot_service as hot
import src.workflows.premarket_workflow as pw
from src.services.account.account_report_service import _report_dates_from_sections, _structure_report_detail
from src.services.llm.llm_service import PROMPT_TEMPLATES

pytestmark = pytest.mark.unit

_OPEN_DAYS = {date(2026, 7, 14), date(2026, 7, 15), date(2026, 7, 16)}  # 周二三四开市


def _fake_latest_open(today=None):
    cursor = today or date.today()
    for _ in range(10):
        if cursor in _OPEN_DAYS or (cursor < min(_OPEN_DAYS) and cursor.weekday() < 5):
            return cursor
        cursor = date.fromordinal(cursor.toordinal() - 1)
    return None


# ─────────────── latest_closed_trade_date:时刻感知 ───────────────
def test_latest_closed_trade_date_premarket_is_previous_open_day(monkeypatch):
    monkeypatch.setattr(freshness, "latest_open_trade_date", _fake_latest_open)
    assert freshness.latest_closed_trade_date(datetime(2026, 7, 16, 7, 30)) == date(2026, 7, 15)  # ★盘前=昨收日


def test_latest_closed_trade_date_after_close_is_today(monkeypatch):
    monkeypatch.setattr(freshness, "latest_open_trade_date", _fake_latest_open)
    assert freshness.latest_closed_trade_date(datetime(2026, 7, 16, 15, 1)) == date(2026, 7, 16)  # 收盘后=当日
    assert freshness.latest_closed_trade_date(datetime(2026, 7, 16, 14, 59)) == date(2026, 7, 15)  # 盘中仍=昨收


def test_latest_closed_trade_date_non_trade_day(monkeypatch):
    monkeypatch.setattr(freshness, "latest_open_trade_date", _fake_latest_open)
    assert freshness.latest_closed_trade_date(datetime(2026, 7, 18, 12, 0)) == date(2026, 7, 16)  # 周六→周四


# ─────────────── ① 质量门:假时钟 07:30 取 07-15 ───────────────
def test_quality_gate_target_premarket_uses_market_data_as_of(monkeypatch):
    monkeypatch.setattr(gate, "latest_closed_trade_date", lambda now=None: date(2026, 7, 15) if now.hour < 15 else date(2026, 7, 16))
    monkeypatch.setattr(gate, "latest_open_trade_date", lambda d: _fake_latest_open(d))
    spec = {"target_kind": "trade"}
    # ★根因场景:07:30 评「现在」→ target=07-15(修前 latest_open(07-16)=07-16=假 DEGRADED)
    assert gate._target_date(spec, date(2026, 7, 16), now=datetime(2026, 7, 16, 7, 30)) == date(2026, 7, 15)
    # 盘后 20:00 → 当日(收盘完成)
    assert gate._target_date(spec, date(2026, 7, 16), now=datetime(2026, 7, 16, 20, 0)) == date(2026, 7, 16)
    # 历史回看(as_of<今天)→ 该日收盘完成·维持 latest_open 语义
    assert gate._target_date(spec, date(2026, 7, 14), now=datetime(2026, 7, 16, 7, 30)) == date(2026, 7, 14)


# ─────────────── ③ 热榜:trade_date=最新已收盘交易日(禁抓取日冒充) ───────────────
def test_hot_persist_trade_date_is_closed_trade_date_not_snapshot_date(monkeypatch):
    captured: dict = {}

    class FakeStore:
        def upsert_ths_hot_stocks(self, payload, *, ingest_batch_id):
            captured["payload"] = payload
            return len(payload)

    monkeypatch.setattr(hot, "TimescaleHistoricalStore", FakeStore)
    monkeypatch.setattr(freshness, "latest_closed_trade_date", lambda now=None: date(2026, 7, 15))
    out = hot._persist_hot_stocks([{"ts_code": "600519.SH", "order": 1}], hot_type="hour", list_type="stock")
    assert out == 1
    row = captured["payload"][0]
    assert row["trade_date"] == date(2026, 7, 15)  # ★=最新已收盘交易日
    assert row["snapshot_time"].date() != row["trade_date"] or row["snapshot_time"].hour >= 15  # 抓取日不再冒充


def test_hot_persist_calendar_failure_falls_back_to_snapshot_date(monkeypatch):
    captured: dict = {}

    class FakeStore:
        def upsert_ths_hot_stocks(self, payload, *, ingest_batch_id):
            captured["payload"] = payload
            return len(payload)

    monkeypatch.setattr(hot, "TimescaleHistoricalStore", FakeStore)
    monkeypatch.setattr(freshness, "latest_closed_trade_date", lambda now=None: (_ for _ in ()).throw(RuntimeError("calendar down")))
    hot._persist_hot_stocks([{"ts_code": "600519.SH"}], hot_type="hour", list_type="stock")
    assert captured["payload"][0]["trade_date"] == captured["payload"][0]["snapshot_time"].date()  # 回退修前口径不臆造


# ─────────────── ② prompt 双标注 + 段名去「今日」 ───────────────
def test_prompt_carries_dual_as_of_and_no_today_hot_section():
    state = {
        "trade_date": "2026-07-16",
        "market_data_as_of": "2026-07-15",
        "news_cutoff_at": "2026-07-16T07:30",
        "strong_stocks": [{"name": "博瑞医药", "ts_code": "688166.SH", "pct_chg": 20.01, "reason_tags": [], "analyse_title": "医药"}],
    }
    prompt = pw._build_user_prompt(state)
    assert "行情/估值/涨跌幅数据截至 2026-07-15" in prompt and "最新已收盘交易日" in prompt
    assert "新闻/热榜信息截至 2026-07-16T07:30" in prompt
    assert "## 强势股归因（同花顺热榜·上一交易日涨幅 ≥ 7%）" in prompt
    assert "今日强势股归因" not in prompt  # ★段名去「今日」
    assert "上一交易日 +20.01%" in prompt  # 涨跌幅逐行标口径


def test_markdown_report_carries_data_semantics_section():
    state = {"trade_date": "2026-07-16", "market_data_as_of": "2026-07-15", "news_cutoff_at": "2026-07-16T07:30",
             "data_quality": {}, "llm_content": "ok", "llm_meta": {}}
    md = pw._compose_markdown(state)
    assert "## 数据口径" in md
    assert "行情/估值/涨跌幅数据截至: 2026-07-15（最新已收盘交易日·非报告日）" in md
    assert "新闻/热榜信息截至: 2026-07-16T07:30" in md


# ─────────────── ④ 守卫短语(双保险)源断言 ───────────────
def test_premarket_summary_guard_forbids_today_phrasing():
    system = PROMPT_TEMPLATES["premarket_summary"]["system"]
    assert "market_data_as_of" in system
    assert "「昨日」「上一交易日」表述" in system
    assert "禁止写成「今日涨停」" in system and "「今日强势」" in system


# ─────────────── ⑤ report_dates 投影(additive meta) ───────────────
def test_report_dates_projection_from_sections():
    sections = [
        {"key": "sector_digests", "digests": []},
        {"key": "report_dates", "report_date": "2026-07-16", "market_data_as_of": "2026-07-15", "news_cutoff_at": "2026-07-16T07:30"},
    ]
    out = _report_dates_from_sections(sections)
    assert out == {"report_date": "2026-07-16", "market_data_as_of": "2026-07-15", "news_cutoff_at": "2026-07-16T07:30"}
    assert _report_dates_from_sections([{"key": "sector_digests"}]) is None  # 存量报告不背此键


# ─────────────── ⑥ 作用域投递:用户当天优先→系统回退→旧用户兜底 ───────────────
def _wire_scope(monkeypatch, *, user_rows, user_record, system_row):
    import src.services.account.account_report_service as ars

    calls = {"system_sql": []}
    monkeypatch.setattr(ars, "list_user_reports", lambda uid, **kw: user_rows)
    monkeypatch.setattr(ars, "get_user_report", lambda uid, rid: dict(user_record) if user_record else None)

    def fake_fetch_one(sql, params):
        calls["system_sql"].append(sql)
        return dict(system_row) if system_row else None

    monkeypatch.setattr(ars, "fetch_one", fake_fetch_one)
    return ars, calls


_SYSTEM_ROW = {
    # ⑥ 回炉:系统报告只落 reports 表(真库证 report_documents 系统行=0 恒空)——fixture=reports 形行
    "id": 140, "report_type": "premarket", "title": "盘前(系统)", "content_markdown": "sys", "status": "ACTIVE",
    "user_id": None, "file_path": "reports/premarket/x.md",
    "sections": '[{"key": "report_dates", "report_date": "2026-07-16", "market_data_as_of": "2026-07-15", "news_cutoff_at": "2026-07-16T07:30"}]',
    "citations": "[]", "missing_sections": "[]",
    "generated_at": datetime(2026, 7, 16, 7, 40), "created_at": datetime(2026, 7, 16, 7, 40),
}


def test_scope_same_day_user_report_wins(monkeypatch):
    shanghai_today = date(2026, 7, 16)
    user_record = {
        "id": 139,
        "report_type": "premarket",
        "generated_at": datetime.combine(shanghai_today, datetime.min.time().replace(hour=8)),
    }
    ars, calls = _wire_scope(monkeypatch, user_rows=[{"id": 139}], user_record=user_record, system_row=_SYSTEM_ROW)
    monkeypatch.setattr(ars, "_shanghai_today", lambda: shanghai_today)
    out = ars.latest_premarket_report(7)
    assert out["scope"] == "user" and out["id"] == 139
    assert not calls["system_sql"]  # 当天用户报告在=不查系统


def test_scope_no_user_report_falls_back_to_system(monkeypatch):
    ars, calls = _wire_scope(monkeypatch, user_rows=[], user_record=None, system_row=_SYSTEM_ROW)
    out = ars.latest_premarket_report(7)
    assert out["scope"] == "system" and out["id"] == 140  # ★调度产系统报告自此可达
    sql = calls["system_sql"][0]
    assert "FROM reports" in sql and "report_documents" not in sql  # ★⑥回炉:直查 reports(两表错位修)
    assert "user_id IS NULL" in sql and "RETRACTED" in sql  # 公共+撤回滤
    # 投影与 ReportDetail 同形(前端无感):基础键 + report_dates 投影 + sections 结构化
    assert out["title"] == "盘前(系统)" and out["created_at"] == datetime(2026, 7, 16, 7, 40)
    assert out["report_dates"]["market_data_as_of"] == "2026-07-15"
    assert isinstance(out["sections"], list) and isinstance(out["citations"], list)


def test_scope_stale_user_report_prefers_fresh_system(monkeypatch):
    stale_user = {"id": 120, "report_type": "premarket", "generated_at": datetime(2026, 7, 10, 8, 0)}
    ars, _ = _wire_scope(monkeypatch, user_rows=[{"id": 120}], user_record=stale_user, system_row=_SYSTEM_ROW)
    out = ars.latest_premarket_report(7)
    assert out["scope"] == "system" and out["id"] == 140  # 旧用户报告不挡最新系统报告


def test_scope_stale_user_report_is_last_resort_when_no_system(monkeypatch):
    stale_user = {"id": 120, "report_type": "premarket", "generated_at": datetime(2026, 7, 10, 8, 0)}
    ars, _ = _wire_scope(monkeypatch, user_rows=[{"id": 120}], user_record=stale_user, system_row=None)
    out = ars.latest_premarket_report(7)
    assert out["scope"] == "user" and out["id"] == 120  # 兜底:不因系统缺报退化成 404


def test_scope_nothing_anywhere_returns_none(monkeypatch):
    ars, _ = _wire_scope(monkeypatch, user_rows=[], user_record=None, system_row=None)
    assert ars.latest_premarket_report(7) is None  # 既有空态(端点 404)


def test_structure_report_detail_projects_report_dates():
    import json

    row = {
        "id": 1, "report_type": "premarket", "title": "盘前", "content_markdown": "x", "status": "ACTIVE",
        "sections": json.dumps([
            {"key": "sector_digests", "digests": [], "degraded": False, "degrade_reasons": []},
            {"key": "report_dates", "report_date": "2026-07-16", "market_data_as_of": "2026-07-15", "news_cutoff_at": "2026-07-16T07:30"},
        ]),
        "citations": "[]", "missing_sections": "[]",
    }
    record = _structure_report_detail(row)
    assert record["report_dates"]["market_data_as_of"] == "2026-07-15"
    assert record["report_dates"]["report_date"] == "2026-07-16"
