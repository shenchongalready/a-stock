"""Readiness scan reads factor snapshot documents in one batch and never live-computes."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

import src.services.report.report_readiness_service as rr

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


def _impact_row(code: str, i: int) -> dict:
    return {
        "ts_code": code, "id": i, "event_type": "earnings", "sources": "cninfo",
        "market_validation": {"status": "VALIDATED"}, "final_confidence": 0.8,
        "impact_direction": "POSITIVE",
    }


def test_dead_event_factor_batch_symbols_are_absent_and_scan_reads_snapshots() -> None:
    src_text = "\n".join(
        path.read_text(encoding="utf-8-sig")
        for path in (ROOT / "src").rglob("*.py")
    )
    scan_source = Path(rr.__file__).read_text(encoding="utf-8-sig")

    assert "event_factor_stats_batch" not in src_text
    assert "list_event_factor_aggregates_batch" not in src_text
    assert "Top-20" not in src_text
    assert "read_latest_factor_snapshot_documents(targets, strict=True)" in scan_source
    scan_body = scan_source[scan_source.index("def scan_report_readiness_targets") :]
    assert "event_factor_stats_batch" not in scan_body


def test_explicit_event_stats_injection_compatibility_skips_single_query(monkeypatch):
    import src.services.factor.factor_service as fs

    monkeypatch.setattr(
        "src.services.event.event_factor_service.event_factor_context_for_stock",
        lambda *a, **k: pytest.fail("event_stock_stats 注入后不许逐股查"),
    )
    # 可选注入 seam 仍供显式调用方兼容；readiness GET/scan 不再走该径。
    ctx = {
        "basic": {}, "daily_basic": {}, "financial": {},
        "quotes": [{"trade_date": "2026-07-16", "close": 10.0}],
        "price_adjustment": {"adjusted": False},
        "incomes": [], "balances": [], "cashflows": [],
        "recent_impacts": [_impact_row("600519.SH", 1)],
    }
    snapshot = fs.compute_factor_snapshot(
        "600519.SH", stock_context=ctx, persist=False,
        market_regime={"dynamic_weights": None},
        event_global_context={"highlights": {}},
        event_stock_stats={"samples": 1, "highlights": {}},
    )
    assert snapshot["ts_code"] == "600519.SH"  # 走通且零逐股 event 查询


def test_scan_prefetch_calls_constant_in_stock_count(monkeypatch):
    calls = {"ctx": 0, "quality": 0, "factor_docs": 0, "factor_date": 0, "compute": 0}
    monkeypatch.setattr(
        "src.services.market.market_data_service.latest_daily_quote_by_codes",
        lambda codes: calls.__setitem__("ctx", calls["ctx"] + 1) or {c: {"ts_code": c, "close": 10.0} for c in codes},
    )
    monkeypatch.setattr(
        "src.services.stock.stock_data_quality_service.load_quality_prefetch_batch",
        lambda codes: calls.__setitem__("quality", calls["quality"] + 1) or {c: {} for c in codes},
    )
    monkeypatch.setattr(
        rr,
        "read_latest_factor_snapshot_documents",
        lambda codes, *, strict: calls.__setitem__("factor_docs", calls["factor_docs"] + 1) or {
            c: {
                "document": {"composite_score": 80.0, "summary": {"missing": []}},
                "data_as_of": date(2026, 7, 16),
                "factor_date": date(2026, 7, 16),
            }
            for c in codes
        },
    )
    monkeypatch.setattr(
        rr,
        "latest_factor_data_date",
        lambda: calls.__setitem__("factor_date", calls["factor_date"] + 1) or date(2026, 7, 16),
    )
    monkeypatch.setattr(
        rr,
        "compute_factor_snapshot",
        lambda *a, **k: calls.__setitem__("compute", calls["compute"] + 1) or pytest.fail("scan 禁实时 compute"),
    )

    def fake_readiness(code, **kw):
        # 快照文档+context/quality 三注入到位，循环内零 factor DB/compute。
        assert kw["quality_prefetched"] is not None
        assert kw["factor_snapshot_document"] == {"composite_score": 80.0, "summary": {"missing": []}}
        assert kw["factor_snapshot_pending"] is False
        return {"ts_code": code, "status": "ready", "grade": "READY", "recommended_actions": []}

    monkeypatch.setattr(rr, "report_readiness", fake_readiness)

    for n, codes in ((3, ["A.SZ", "B.SZ", "C.SH"]), (6, ["A.SZ", "B.SZ", "C.SH", "D.SZ", "E.SZ", "F.SH"])):
        before = dict(calls)
        monkeypatch.setattr(rr, "_target_ts_codes", lambda **kw: list(codes))
        rr.scan_report_readiness_targets(ts_codes=codes)
        delta = {k: calls[k] - before[k] for k in calls}
        assert delta == {"ctx": 1, "quality": 1, "factor_docs": 1, "factor_date": 1, "compute": 0}, (
            f"{n} 股预取调用数须恒为常数(零 N+1): {delta}"
        )


def test_scan_factor_document_read_failure_is_pending_without_refresh_storm(monkeypatch):
    monkeypatch.setattr(
        "src.services.market.market_data_service.latest_daily_quote_by_codes",
        lambda codes: {c: {"ts_code": c, "close": 10.0} for c in codes},
    )
    monkeypatch.setattr("src.services.stock.stock_data_quality_service.load_quality_prefetch_batch", lambda codes: {})

    def boom(codes, *, strict):
        assert strict is True
        raise rr.FactorSnapshotDocumentReadError("database unavailable")

    monkeypatch.setattr(rr, "read_latest_factor_snapshot_documents", boom)
    monkeypatch.setattr(rr, "latest_factor_data_date", lambda: pytest.fail("读失败时不查目标日"))
    enqueued: list = []
    monkeypatch.setattr(rr, "_safe_enqueue_factor_snapshot_refresh", lambda *args: enqueued.append(args))

    seen: list = []

    def fake_readiness(code, **kw):
        seen.append((code, kw["factor_snapshot_document"], kw["factor_snapshot_pending"]))
        return {
            "ts_code": code,
            "status": "pending",
            "score": None,
            "grade": "PENDING",
            "can_generate": False,
            "blocking": [],
            "warnings": [],
            "recommended_actions": [],
            "data_quality": {"summary": {}},
        }

    monkeypatch.setattr(rr, "report_readiness", fake_readiness)
    monkeypatch.setattr(rr, "_target_ts_codes", lambda **kw: ["A.SZ", "B.SZ"])
    out = rr.scan_report_readiness_targets(ts_codes=["A.SZ", "B.SZ"])
    assert seen == [("A.SZ", None, True), ("B.SZ", None, True)]
    assert all(item["status"] == "pending" and item["grade"] == "PENDING" for item in out["items"])
    assert enqueued == []  # DB 故障不放大为 200 个 refresh task
