"""task#14 · scan 批量化(修A)—— 去重 report_readiness 内 stock_data_quality/compute_factor_snapshot
各 2 次的重复调用 + scan 循环外批量预取 stock context 传切片。

批量切片 vs 单股 _load_stock_context 的 **byte 等价护栏**已由 ③-2 的 test_factor_context_batch
::test_batch_assembly_equals_single_load_stock_context 覆盖(已合 master);此处证 dedup + 预取接线。
真库锁(max_locks≥1024)/latency 是 Codex 门。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.services.report import report_readiness_service as rrs
from src.services.report import stock_report_input_service as sris

pytestmark = pytest.mark.unit


def _factor_rows(codes: list[str]) -> dict[str, dict]:
    return {
        str(code).upper(): {
            "document": {"composite_score": 80.0, "summary": {"missing": []}},
            "data_as_of": date(2026, 7, 16),
            "factor_date": date(2026, 7, 16),
        }
        for code in codes
    }


def test_report_readiness_dedups_and_threads_context(monkeypatch):
    calls = {"quality": 0, "factor": 0}
    seen_ctx: list = []
    captured: dict = {}

    def fake_quality(code, prefetched=None):
        calls["quality"] += 1
        return {"items": [], "grade": "READY", "score": 90.0, "recommended_actions": []}

    def fake_factor(code, *, include_external=False, stock_context=None, **kw):
        calls["factor"] += 1
        seen_ctx.append(stock_context)
        return {"summary": {"missing": []}, "composite_score": 80.0}

    def fake_input(code, *, include_research=True, data_quality=None, factors=None, **kw):
        captured["data_quality"] = data_quality
        captured["factors"] = factors
        return {"summary": {}}

    monkeypatch.setattr(rrs, "stock_data_quality", fake_quality)
    monkeypatch.setattr(rrs, "compute_factor_snapshot", fake_factor)
    monkeypatch.setattr(rrs, "stock_report_input_snapshot", fake_input)

    out = rrs.report_readiness("000001.sz", include_research=False, stock_context={"ctx": 1})

    assert calls == {"quality": 1, "factor": 1}  # 各一次(此前各 2 次)
    assert seen_ctx == [{"ctx": 1}]  # stock_context 透传 compute_factor_snapshot
    # 预计算(_safe {ok,data} 形)传给 input snapshot → 它不重算
    assert captured["data_quality"] == {"ok": True, "data": {"items": [], "grade": "READY", "score": 90.0, "recommended_actions": []}}
    assert captured["factors"]["ok"] is True and captured["factors"]["data"]["composite_score"] == 80.0
    assert out["ts_code"] == "000001.SZ" and out["can_generate"] is True


def test_input_snapshot_uses_precomputed_skips_recompute(monkeypatch):
    spy = {"quality": 0, "factor": 0}
    monkeypatch.setattr(sris, "stock_data_quality", lambda *a, **k: spy.update(quality=spy["quality"] + 1))
    monkeypatch.setattr(sris, "compute_factor_snapshot", lambda *a, **k: spy.update(factor=spy["factor"] + 1))

    # 其余 _safe 内部(realtime_quote/valuation/...)在哨兵下触库 → _safe 捕获降级,无需逐个 mock
    out = sris.stock_report_input_snapshot(
        "000001.SZ", include_research=False,
        data_quality={"ok": True, "data": {"grade": "B", "score": 70}},
        factors={"ok": True, "data": {"summary": {"missing": []}, "composite_score": 1.0}},
    )

    assert spy == {"quality": 0, "factor": 0}  # 预提供 → stock_data_quality/compute_factor_snapshot 不被调
    assert out["data_quality"] == {"ok": True, "data": {"grade": "B", "score": 70}}
    assert out["inputs"]["factors"]["data"]["composite_score"] == 1.0


def test_scan_prefetches_contexts_once_and_passes_slice(monkeypatch):
    import src.services.market.market_data_service as mds

    batch_calls = {"n": 0}
    seen: list = []

    def fake_batch(codes):
        batch_calls["n"] += 1
        return {str(c).upper(): {"ts_code": str(c).upper(), "close": 10.0} for c in codes}

    def fake_readiness(code, *, include_research=True, stock_context=None, light=False, **kw):
        seen.append((code, stock_context, light, kw["factor_snapshot_document"], kw["factor_snapshot_pending"]))
        return {"grade": "READY", "recommended_actions": []}

    monkeypatch.setattr(mds, "latest_daily_quote_by_codes", fake_batch)  # scan 内 lazy import → patch 源模块
    monkeypatch.setattr(rrs, "_target_ts_codes", lambda **k: ["A.SZ", "B.SZ", "C.SH"])
    monkeypatch.setattr(rrs, "read_latest_factor_snapshot_documents", lambda codes, *, strict: _factor_rows(codes))
    monkeypatch.setattr(rrs, "latest_factor_data_date", lambda: date(2026, 7, 16))
    monkeypatch.setattr(rrs, "report_readiness", fake_readiness)

    out = rrs.scan_report_readiness_targets(ts_codes=["A.SZ", "B.SZ", "C.SH"])

    assert batch_calls["n"] == 1  # 循环外只批量预取一次
    # 各股拿自己的切片 + 修D light=True(跳重服务扇出)
    assert seen == [
        ("A.SZ", {"quotes": [{"ts_code": "A.SZ", "close": 10.0}]}, True, _factor_rows(["A.SZ"])["A.SZ"]["document"], False),
        ("B.SZ", {"quotes": [{"ts_code": "B.SZ", "close": 10.0}]}, True, _factor_rows(["B.SZ"])["B.SZ"]["document"], False),
        ("C.SH", {"quotes": [{"ts_code": "C.SH", "close": 10.0}]}, True, _factor_rows(["C.SH"])["C.SH"]["document"], False),
    ]
    assert all("daily_basic" not in item[1] for item in seen)  # GET 仍是 quote-only 窄 context
    assert out["target_count"] == 3


def test_repair_scan_uses_full_factor_context(monkeypatch):
    import src.services.factor.factor_parts.context_batch as cb
    import src.services.market.market_data_service as mds

    full_context = {
        "quotes": [{"ts_code": "A.SZ", "close": 10.0}],
        "daily_basic": {"ts_code": "A.SZ", "pe_ttm": 12.0},
        "financial": {"ts_code": "A.SZ", "roe": 0.15},
        "price_adjustment": {"adjusted": True},
    }
    calls = {"full": 0}

    def fake_full(codes):
        calls["full"] += 1
        assert codes == ["A.SZ"]
        return {"A.SZ": full_context}

    monkeypatch.setattr(cb, "load_stock_contexts_batch", fake_full)
    monkeypatch.setattr(mds, "latest_daily_quote_by_codes", lambda codes: pytest.fail("repair 禁用 quote-only context"))
    monkeypatch.setattr(rrs, "read_latest_factor_snapshot_documents", lambda *a, **k: pytest.fail("repair 不读快照"))
    monkeypatch.setattr(rrs, "latest_factor_data_date", lambda: pytest.fail("repair 不查快照目标日"))
    monkeypatch.setattr(rrs, "_target_ts_codes", lambda **k: ["A.SZ"])
    monkeypatch.setattr(
        "src.services.stock.stock_data_quality_service.load_quality_prefetch_batch",
        lambda codes: {"A.SZ": {}},
    )

    seen: list = []

    def fake_readiness(code, *, stock_context=None, **kw):
        assert stock_context is full_context
        assert stock_context["daily_basic"]["pe_ttm"] == 12.0
        seen.append((code, kw["factor_snapshot_document"], kw["factor_snapshot_pending"]))
        return {"ts_code": code, "grade": "READY", "recommended_actions": []}

    monkeypatch.setattr(rrs, "report_readiness", fake_readiness)
    out = rrs.scan_report_readiness_targets(ts_codes=["A.SZ"], repair=True)
    assert calls == {"full": 1}
    assert seen == [("A.SZ", None, False)]
    assert out["repair"] is True


def test_scan_prefetch_failure_falls_back_to_single(monkeypatch):
    import src.services.market.market_data_service as mds

    def boom(codes):
        raise RuntimeError("batch unavailable")

    seen: list = []
    monkeypatch.setattr(mds, "latest_daily_quote_by_codes", boom)
    monkeypatch.setattr(rrs, "_target_ts_codes", lambda **k: ["A.SZ"])
    monkeypatch.setattr(rrs, "read_latest_factor_snapshot_documents", lambda codes, *, strict: _factor_rows(codes))
    monkeypatch.setattr(rrs, "latest_factor_data_date", lambda: date(2026, 7, 16))
    monkeypatch.setattr(rrs, "report_readiness", lambda code, *, include_research=True, stock_context=None, light=False, **kw: seen.append(stock_context) or {"grade": "READY"})

    rrs.scan_report_readiness_targets(ts_codes=["A.SZ"])

    assert seen == [None]  # 预取炸 → {} → 各股 stock_context=None 回退单股自载(graceful)
