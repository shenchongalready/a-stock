"""观测性维 H3(2026-07-14):degraded 诚实链——H3-1 sector_digests_meta 投影/
H3-2 新闻源失败折进 degrade_reasons/H3-3 hint 补召回降级并入 sink。"""

from __future__ import annotations

import json

import pytest

import src.services.event.event_extractor_service as extractor
import src.workflows.event_driven_news_workflow as wf
from src.services.account.account_report_service import _structure_report_detail

pytestmark = pytest.mark.unit


# ---- P-6 · H3-1:sector_digests_meta 两态 ------------------------------------

def _report_row(*, degraded: bool, reasons: list) -> dict:
    return {
        "id": 1,
        "report_type": "premarket",
        "title": "盘前报告",
        "content_markdown": "x",
        "status": "ACTIVE",
        "sections": json.dumps(
            [
                {
                    "key": "sector_digests",
                    "title": "赛道要点",
                    "digests": [{"track": "ai", "summary": "s"}],
                    "degraded": degraded,
                    "degrade_reasons": reasons,
                }
            ]
        ),
        "citations": "[]",
        "missing_sections": "[]",
    }


def test_p6_degraded_report_meta_true() -> None:
    record = _structure_report_detail(_report_row(degraded=True, reasons=[{"stage": "digest_llm", "error": "timeout"}]))
    meta = record["sector_digests_meta"]
    assert meta["degraded"] is True
    assert meta["degrade_reasons"] and meta["degrade_reasons"][0]["stage"] == "digest_llm"
    assert record["sector_digests"]  # digests 投影不受影响


def test_p6_healthy_report_meta_false() -> None:
    record = _structure_report_detail(_report_row(degraded=False, reasons=[]))
    meta = record["sector_digests_meta"]
    assert meta["degraded"] is False and meta["degrade_reasons"] == []
    # SECTOR-DIGEST-COVERAGE:meta 携双覆盖率(存量 fixture 无三键 → 按现状缺省 covered=len(digests)=1)
    assert meta["structural_coverage"] == {"covered": 1, "total": 12}
    assert meta["llm_omitted"] == 0


def test_p6_non_premarket_report_carries_neither_key() -> None:
    row = _report_row(degraded=False, reasons=[])
    row["sections"] = "[]"
    record = _structure_report_detail(row)
    assert "sector_digests" not in record
    assert "sector_digests_meta" not in record


# ---- P-7 · H3-2:新闻源失败折进 degrade_reasons --------------------------------

def test_p7_source_failure_lands_in_degrade_reasons(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    monkeypatch.setattr(
        wf,
        "sync_news",
        lambda **kw: {
            "sources": ["eastmoney_global", "gdelt"],
            "results": [
                {"source": "eastmoney_global", "ok": True, "fetched": 3},
                {"source": "gdelt", "ok": False, "error": "http 503"},
            ],
        },
    )
    monkeypatch.setattr(
        wf,
        "extract_events_from_recent_news",
        lambda **kw: {"created": 0, "skipped": 0, "event_ids": [], "degraded": False, "degrade_reasons": []},
    )
    monkeypatch.setattr(
        wf,
        "create_impacts_for_events",
        lambda ids: {"created": 0, "skipped": 0, "degraded": False, "degrade_reasons": []},
    )
    monkeypatch.setattr(wf, "_save_event_report", lambda impacts, **kw: captured.update(kw) or {"id": 1})

    out = wf.run_event_driven_news_workflow(write_report=True, include_market_signals=False, validate_market=False)

    reasons = captured["degrade_reasons"]
    assert {"stage": "news_sync", "source": "gdelt", "error": "http 503"} in reasons
    assert not any(item.get("source") == "eastmoney_global" for item in reasons)  # ok 源不误报
    assert out["report"] == {"id": 1}


# ---- H3-3:hint 补召回降级并入 sink --------------------------------------------

def test_h33_hint_recall_failure_appends_to_sink(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        extractor, "get_mapping_snapshot", lambda **kw: (_ for _ in ()).throw(RuntimeError("snapshot down"))
    )
    sink: list = []
    news = {"id": 7, "sector_hint": "ai", "title": "t"}
    out = extractor._hint_only_topics(news, text_topics=[], degrade_sink=sink)
    assert out == []  # 不毁正文链
    assert sink and sink[0]["stage"] == "hint_recall" and sink[0]["sector_hint"] == "ai"
    # 兼容径:sink 未传不炸
    assert extractor._hint_only_topics(news, text_topics=[]) == []
