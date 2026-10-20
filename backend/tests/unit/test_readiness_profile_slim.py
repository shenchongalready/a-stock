"""DP-P0-1 二次回炉(2026-07-17):①先剖后修=scan 分段计时装置(五预取段+循环段·
恒记结构化日志+进程指标·真环境 30 股分布归 Codex-DB 报架构师·修法据数定);
②体积门=items 摘要投影(200 股 812KB→<100KB·完整 detail 走单股端点)。
③两门新口径:等价=同轮新旧 BYTE_EQUAL·零写=read_only 重放(归真核)。无真库无网。"""
from __future__ import annotations

import json
import logging
from datetime import date

import pytest

import src.services.report.report_readiness_service as rr

pytestmark = pytest.mark.unit


def _full_row(code: str) -> dict:
    return {
        "ts_code": code, "generated_at": "2026-07-17", "status": "ready",
        "score": 82.5, "grade": "READY", "can_generate": True,
        "blocking": [{"kind": "data_quality", "key": "daily_quotes", "label": "日线行情", "status": "FAIL", "reason": "x" * 120}],
        "warnings": [{"kind": "factor", "key": "missing_factors", "label": "缺失因子", "status": "WARN", "reason": "y" * 120, "items": ["a", "b"]}],
        "recommended_actions": [{"action": "sync_daily_quotes", "label": "同步日线", "reason": "z" * 80}],
        "summary": {"data_quality_grade": "B", "composite_score": 61.0, "missing_factors": []},
        "data_quality": {
            "grade": "B", "score": 70.0,
            "summary": {"ok": 8, "warn": 1, "fail": 1, "missing_keys": ["daily_quotes"], "stale_keys": []},
            "items": [{"key": f"k{i}", "label": "L", "table": "t", "need": "n" * 40, "row_count": 100,
                       "earliest": "2020-01-01", "latest": "2026-07-16", "age_days": 1,
                       "status": "OK", "reason": "r" * 60, "summary_refreshed_at": "2026-07-17"} for i in range(10)],
            "recommended_actions": [],
        },
    }


def _factor_rows(codes: list[str]) -> dict[str, dict]:
    return {
        str(code).upper(): {
            "document": {"composite_score": 82.5, "summary": {"missing": []}},
            "data_as_of": date(2026, 7, 16),
            "factor_date": date(2026, 7, 16),
        }
        for code in codes
    }


def _mock_factor_reads(monkeypatch) -> None:
    monkeypatch.setattr(rr, "read_latest_factor_snapshot_documents", lambda codes, *, strict: _factor_rows(codes))
    monkeypatch.setattr(rr, "latest_factor_data_date", lambda: date(2026, 7, 16))


# ─────────────── ② 体积门:摘要投影 ───────────────
def test_summary_item_projection_shape():
    item = rr._readiness_summary_item(_full_row("600519.SH"))
    assert item["ts_code"] == "600519.SH" and item["grade"] == "READY" and item["can_generate"] is True
    assert item["blocking_count"] == 1 and item["blocking_keys"] == ["daily_quotes"]
    assert item["warning_count"] == 1 and item["warning_keys"] == ["missing_factors"]
    assert item["recommended_action_keys"] == ["sync_daily_quotes"]
    assert item["data_quality_summary"]["missing_keys"] == ["daily_quotes"]
    assert "data_quality" not in item and "blocking" not in item  # 全文明细砍净(812KB 主体)
    assert "generated_at" not in item and "summary" not in item


def test_projection_volume_under_gate():
    # 200 股摘要投影未压缩体积粗估:< 100KB(fixture 键值取实际量级)
    items = [rr._readiness_summary_item(_full_row(f"{600000 + i}.SH")) for i in range(200)]
    size_kb = len(json.dumps(items, ensure_ascii=False).encode("utf-8")) / 1024
    full_kb = len(json.dumps([_full_row(f"{600000 + i}.SH") for i in range(200)], ensure_ascii=False).encode("utf-8")) / 1024
    assert size_kb < 100, f"摘要投影 200 股={size_kb:.0f}KB 仍超门"
    assert size_kb < full_kb / 4  # 至少 4× 收缩(完整形 fixture≈{:.0f}KB)".format(full_kb)


def test_scan_emits_projected_items_and_keeps_summary_on_full_rows(monkeypatch):
    monkeypatch.setattr(
        "src.services.market.market_data_service.latest_daily_quote_by_codes",
        lambda codes: {c: {"ts_code": c, "trade_date": date(2026, 7, 16), "close": 10.0} for c in codes},
    )
    monkeypatch.setattr("src.services.stock.stock_data_quality_service.load_quality_prefetch_batch", lambda codes: {})
    _mock_factor_reads(monkeypatch)
    monkeypatch.setattr(rr, "report_readiness", lambda code, **kw: _full_row(code))
    monkeypatch.setattr(rr, "_target_ts_codes", lambda **kw: ["600519.SH"])
    out = rr.scan_report_readiness_targets(ts_codes=["600519.SH"])
    assert "data_quality" not in out["items"][0] and out["items"][0]["blocking_keys"] == ["daily_quotes"]
    # 顶层 summary 用完整行算(READY 不因投影丢)
    assert out["summary"]["count"] == 1 and out["summary"]["with_actions"] == 1


# ─────────────── ① 计时装置:分段齐+日志一行+指标 ───────────────
def test_scan_timings_logged_and_recorded(monkeypatch, caplog):
    import src.infrastructure.metrics as metrics

    reg = metrics.MetricsRegistry(role="test")
    monkeypatch.setattr(metrics, "_REGISTRY", reg)
    monkeypatch.setattr(
        "src.services.market.market_data_service.latest_daily_quote_by_codes",
        lambda codes: {c: {"ts_code": c, "trade_date": date(2026, 7, 16), "close": 10.0} for c in codes},
    )
    monkeypatch.setattr("src.services.stock.stock_data_quality_service.load_quality_prefetch_batch", lambda codes: {})
    _mock_factor_reads(monkeypatch)
    monkeypatch.setattr(rr, "report_readiness", lambda code, **kw: _full_row(code))
    monkeypatch.setattr(rr, "_target_ts_codes", lambda **kw: ["A.SZ", "B.SZ"])
    with caplog.at_level(logging.INFO, logger="src.services.report.report_readiness_service"):
        rr.scan_report_readiness_targets(ts_codes=["A.SZ", "B.SZ"])
    line = next(r.message for r in caplog.records if "readiness scan timings" in r.message)
    for stage in ("prefetch_contexts_ms", "prefetch_quality_ms", "prefetch_factor_documents_ms",
                  "prefetch_factor_data_date_ms", "loop_total_ms",
                  "loop_avg_per_stock_ms", "loop_slowest_ms"):
        assert stage in line  # ★逐层分段齐(真环境跑出的分布=第二瓶颈定位依据)
    assert "targets=2" in line
    snap = reg.snapshot()
    stages = {tuple(e["labels"])[0] for e in snap["histograms"]["readiness_scan_stage_ms"]}
    assert "loop_total_ms" in stages and "prefetch_contexts_ms" in stages  # 指标同录(dashboard 可见)


def test_timing_instrument_never_breaks_scan(monkeypatch):
    monkeypatch.setattr(
        "src.services.market.market_data_service.latest_daily_quote_by_codes",
        lambda codes: {c: {"ts_code": c} for c in codes},
    )
    monkeypatch.setattr("src.services.stock.stock_data_quality_service.load_quality_prefetch_batch", lambda codes: {})
    _mock_factor_reads(monkeypatch)
    monkeypatch.setattr(rr, "report_readiness", lambda code, **kw: {"ts_code": code, "grade": "READY", "recommended_actions": []})
    monkeypatch.setattr(rr, "_target_ts_codes", lambda **kw: ["A.SZ"])
    monkeypatch.setattr("src.infrastructure.metrics.get_registry", lambda: pytest.fail if False else (_ for _ in ()).throw(RuntimeError("metrics down")))
    out = rr.scan_report_readiness_targets(ts_codes=["A.SZ"])  # 指标层炸=装置吞掉·扫描不伤
    assert out["target_count"] == 1
