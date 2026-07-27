"""EVENT-NEWS-SILENT-DEGRADE-HARDENING · T3(extract)/T6(parse_topics) 显式降级信号(DE-FAB、保守版)。

保守版:加 degraded+degrade_reasons(additive),**不重分类 skipped**——created/skipped 数值不变、只加信号。
失败如实标 degraded+reason、不静默空、不造假。
"""
from __future__ import annotations

import pytest

import src.services.event.event_extractor_service as ext
import src.workflows.event_driven_news_workflow as wf

pytestmark = pytest.mark.unit


# ── T6 · create_impacts parse_topics 降级 ──
def test_t6_bad_affected_topics_signals_degrade_without_changing_counts(monkeypatch):
    events = [
        {"event_id": "e1", "event_title": "E1", "affected_topics": "{bad json"},  # 坏 JSON → 降级
        {"event_id": "e2", "event_title": "E2", "affected_topics": '["t1"]'},      # 正常
    ]
    monkeypatch.setattr(wf, "list_events_by_ids", lambda ids: events)
    monkeypatch.setattr(wf, "_direct_stock_targets_for_event", lambda eid: [])
    monkeypatch.setattr(wf, "candidate_impacts_for_topics", lambda topics, limit_per_topic=8: [])

    out = wf.create_impacts_for_events(["e1", "e2"])

    assert out["degraded"] is True
    assert any(r["stage"] == "parse_topics" and r["event_id"] == "e1" for r in out["degrade_reasons"])
    assert out["created"] == 0 and out["skipped"] == 0  # 数值不变:topic 降级不重分类(direct 不阻断、topic 本就空)


def test_t6_clean_topics_no_degrade(monkeypatch):
    monkeypatch.setattr(wf, "list_events_by_ids", lambda ids: [{"event_id": "e1", "event_title": "E1", "affected_topics": '["t1"]'}])
    monkeypatch.setattr(wf, "_direct_stock_targets_for_event", lambda eid: [])
    monkeypatch.setattr(wf, "candidate_impacts_for_topics", lambda topics, limit_per_topic=8: [])

    out = wf.create_impacts_for_events(["e1"])
    assert out["degraded"] is False and out["degrade_reasons"] == []


# ── T3 · extract mapping snapshot(C-0a 改喝井) / per-row 降级 ──
def test_t3_mapping_snapshot_failure_signals_degrade(monkeypatch):
    def boom():
        raise RuntimeError("mapping broken")

    monkeypatch.setattr(ext, "get_mapping_snapshot", boom)  # C-0a:唯一入口(DB)失败 → 显式降级
    out = ext.extract_events_from_recent_news(limit=10)

    assert out["degraded"] is True
    assert out["degrade_reasons"][0]["stage"] == "mapping_snapshot"
    assert out["created"] == 0 and out["skipped"] == 0 and out["event_ids"] == []


def test_t3_per_row_extract_failure_signals_degrade_without_changing_counts(monkeypatch):
    rows = [{"id": 1, "postgres_news_id": 11}, {"id": 2, "postgres_news_id": 12}]

    class _Outcome:
        created = 1
        skipped = 0
        event_ids = ["ev2"]

    # H3-3(2026-07-14):_extract_event_from_row 加 degrade_sink 形参·mock 靶签名跟进
    def fake_row(news, mapping, check_existing=True, degrade_sink=None):
        if news.get("id") == 1:
            raise ValueError("extract boom")  # 单条失败
        return _Outcome()

    monkeypatch.setattr(ext, "_extract_event_from_row", fake_row)
    out = ext._extract_events_from_rows(rows, {})

    assert out["degraded"] is True
    assert any(r["stage"] == "extract_row" and r["news_id"] == 11 for r in out["degrade_reasons"])
    assert out["created"] == 1 and out["skipped"] == 0  # 成功行计数不变、失败行不计入 created/skipped(只记降级)


def test_t3_clean_rows_no_degrade(monkeypatch):
    class _Outcome:
        created = 1
        skipped = 0
        event_ids = ["ev"]

    monkeypatch.setattr(ext, "_extract_event_from_row", lambda news, mapping, check_existing=True, degrade_sink=None: _Outcome())
    out = ext._extract_events_from_rows([{"id": 1}], {})
    assert out["degraded"] is False and out["degrade_reasons"] == [] and out["created"] == 1


# ── 报告透传 ──
def _stub_report(monkeypatch) -> dict:
    captured: dict = {}
    monkeypatch.setattr(wf, "list_recent_event_impacts_for_report", lambda event_ids=None, limit=30: [])
    monkeypatch.setattr(wf, "assess_required_datasets", lambda ds, as_of=None: {"status": "fresh", "grade": "OK", "reasons": []})
    monkeypatch.setattr(wf, "save_report", lambda **kw: captured.update(kw) or {"id": 1, "file_path": "x"})
    return captured


def test_report_includes_degrade_line(monkeypatch):
    cap = _stub_report(monkeypatch)
    wf._save_event_report(
        {"created": 0},
        degrade_reasons=[{"stage": "parse_topics", "event_id": "e1", "error": "boom"}],
        family_id=None, user_id=None, account_id=None,
    )
    assert "本轮降级" in cap["content_markdown"] and "parse_topics" in cap["content_markdown"]


def test_report_no_degrade_line_when_clean(monkeypatch):
    cap = _stub_report(monkeypatch)
    wf._save_event_report({"created": 5}, degrade_reasons=[], family_id=None, user_id=None, account_id=None)
    assert "本轮降级" not in cap["content_markdown"]
