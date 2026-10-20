"""修复车第一批 · 线 B 三项(2026-07-10):F-003 list_health 过滤现役源 /
F-004 summary 刷新龄纳入降级理由 / DI-1 event_stock_impacts 写口 A 股过滤。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit


# ─────────────── F-003:退役源 row 不回流 ───────────────

class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


def test_f003_list_health_excludes_retired_keeps_dynamic(monkeypatch):
    import src.services.data_sync.data_source_health_service as dsh

    registered_key = dsh.SOURCES[0]["key"]
    assert "rss_dynamic_36kr" not in {s["key"] for s in dsh.SOURCES}  # 前提:确非静态注册源
    rows = [
        {"source_key": registered_key, "category": "a", "status": "OK", "checked_at": datetime(2026, 7, 10, 6, 0)},
        # 动态 RSS 源(不在静态 SOURCES 注册表·~106 个合法 row 的代表)——回炉承重闸:必须保留
        {"source_key": "rss_dynamic_36kr", "category": "news", "status": "OK", "checked_at": datetime(2026, 7, 10, 6, 0)},
        # 退役源(F-003 现场:north_minute 旧 row 曾回流显 OK)
        {"source_key": "north_minute", "category": "quote", "status": "OK", "checked_at": datetime(2026, 6, 1, 6, 0)},
    ]

    @contextmanager
    def fake_scope():
        yield SimpleNamespace(execute=lambda *_a, **_k: _FakeResult(rows))

    monkeypatch.setattr(dsh, "session_scope", fake_scope)
    out = dsh.list_health()
    keys = [r["source_key"] for r in out["results"]]
    assert "north_minute" not in keys  # ① 退役被排除
    assert "rss_dynamic_36kr" in keys and registered_key in keys  # ② 动态 RSS 仍在(防「只留静态」误杀)
    assert out["summary"]["total"] == 2
    assert out["summary"]["retired_excluded"] == 1
    assert out["summary"]["ok"] == 2  # 退役 OK row 不计入;动态源正常计入


def test_f003_source_assertion_exclude_not_include():
    # 源断言:过滤基准 = RETIRED_SOURCE_KEYS 黑名单排除(exclude),不是 include 静态注册表
    import inspect

    import src.services.data_sync.data_source_health_service as dsh

    assert "north_minute" in dsh.RETIRED_SOURCE_KEYS
    src = inspect.getsource(dsh.list_health)
    assert "not in RETIRED_SOURCE_KEYS" in src
    assert "retired_excluded" in src


# ─────────────── F-004:summary 刷新龄纳入降级理由 ───────────────

def _quality_item(monkeypatch, *, latest_age_days: int, summary_age_days: int | None):
    import src.services.stock.stock_data_quality_service as dq

    today = date.today()
    summary_row = {
        "row_count": 100,
        "earliest": today - timedelta(days=900),
        "latest": today - timedelta(days=latest_age_days),
        "updated_at": (today - timedelta(days=summary_age_days)) if summary_age_days is not None else None,
    }
    monkeypatch.setattr(dq, "read_coverage_summary", lambda *_a, **_k: summary_row)
    spec = next(s for s in dq.TABLES if s["table"] == "daily_quotes")
    return dq._coverage_item("000001.SZ", spec)


def test_f004_stale_summary_annotates_degrade_reason(monkeypatch):
    # 数据显旧(WARN/FAIL)且 summary 自身 >2 天未刷新 → 理由标注「摘要未刷新可能夸大」
    item = _quality_item(monkeypatch, latest_age_days=20, summary_age_days=15)
    assert item["status"] == "WARN"
    assert "未刷新" in item["reason"] and "15 天" in item["reason"]
    assert item["summary_refreshed_at"] is not None


def test_f004_fresh_summary_reason_unchanged(monkeypatch):
    # summary 新鲜(≤2 天)→ 理由不加注;OK 态即便 summary 旧也不加注(只注降级项)
    item = _quality_item(monkeypatch, latest_age_days=20, summary_age_days=1)
    assert "未刷新" not in item["reason"]
    item_ok = _quality_item(monkeypatch, latest_age_days=2, summary_age_days=30)
    assert item_ok["status"] == "OK" and "未刷新" not in item_ok["reason"]


# ─────────────── DI-1:写口 A 股 6 位码过滤 ───────────────

def _capture_insert(monkeypatch):
    import src.services.event_query.impacts as imp

    calls: list[dict] = []

    def fake_insert(_sql, payload):
        calls.append(payload)
        return {"id": 1}

    monkeypatch.setattr(imp, "fetch_one_returning", fake_insert)
    return imp, calls


@pytest.mark.parametrize("bad", ["01777.SZ", "08299.SH", "00700.HK", "AAPL", "", None, "1234567.SZ"])
def test_di1_rejects_non_a_share_codes(monkeypatch, bad):
    imp, calls = _capture_insert(monkeypatch)
    imp.insert_event_impact({"event_id": "e1", "ts_code": bad, "metadata": {}})
    assert calls == []  # 拒写:不落库(自然也无扇出)


@pytest.mark.parametrize("good", ["000001.SZ", "600519.SH", "830799.BJ", "  600000.sh "])
def test_di1_accepts_a_share_codes(monkeypatch, good):
    imp, calls = _capture_insert(monkeypatch)
    # metadata 置 PROPOSED 走影子门 return,避免触发扇出旁路
    imp.insert_event_impact({"event_id": "e1", "ts_code": good, "metadata": {"mapping_status": "PROPOSED"}})
    assert len(calls) == 1
