"""task#14 修D · light readiness 路径 —— 跳 stock_report_input_snapshot 单股重服务/外呼扇出。

readiness 判定(blocking/grade/score/...)不读 inputs,故 light 与 full 的核心字段逐字段等价;只
current_price/quote_time 不同(light 从 stock_context 最新 daily_quote close 派生、收盘 as-of)。真库 scan
latency before/after 是 Codex 门;此处证等价 + 派生 + 跳重服务。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.services.report import report_readiness_service as rrs

pytestmark = pytest.mark.unit

_QUALITY = {
    "items": [{"key": "daily_quotes", "status": "FAIL", "label": "日线", "reason": "缺"}],
    "grade": "B", "score": 70.0,
    "recommended_actions": [{"action": "sync_x", "label": "x", "reason": "r", "key": "announcement_insights"}],
}
_FACTORS = {"summary": {"missing": ["valuation"]}, "composite_score": 55.0}
_CTX = {"quotes": [{"close": 11.0, "trade_date": date(2026, 6, 25)}, {"close": 11.5, "trade_date": date(2026, 6, 26)}]}


def _install(monkeypatch, input_called: list):
    monkeypatch.setattr(rrs, "stock_data_quality", lambda code, prefetched=None: dict(_QUALITY))
    monkeypatch.setattr(rrs, "compute_factor_snapshot", lambda code, *, include_external=False, stock_context=None, **kw: dict(_FACTORS))

    def fake_input(code, *, include_research=True, data_quality=None, factors=None, **kw):
        input_called.append(code)
        return {"summary": {"current_price": 12.3, "quote_time": "2026-06-26T15:00:00"}}

    monkeypatch.setattr(rrs, "stock_report_input_snapshot", fake_input)


def _strip(readiness: dict) -> dict:
    out = {k: v for k, v in readiness.items() if k != "summary"}
    out["summary"] = {k: v for k, v in (readiness.get("summary") or {}).items() if k not in {"current_price", "quote_time"}}
    return out


def test_light_vs_full_readiness_core_fields_identical(monkeypatch):
    calls: list = []
    _install(monkeypatch, calls)
    full = rrs.report_readiness("000001.SZ", include_research=False, light=False)
    light = rrs.report_readiness("000001.SZ", include_research=False, stock_context=_CTX, light=True)

    # 核心 readiness 字段逐字段等价(blocking/grade/score/can_generate/recommended_actions/warnings/
    # summary.composite_score/missing_factors/data_quality);仅 current_price/quote_time 除外
    assert _strip(light) == _strip(full)
    # 抽样确认关键字段
    for k in ("blocking", "grade", "score", "can_generate", "recommended_actions", "warnings"):
        assert light[k] == full[k]
    assert light["grade"] == "BLOCKED" and light["can_generate"] is False  # daily_quotes FAIL → blocking
    assert light["summary"]["composite_score"] == 55.0 and light["summary"]["missing_factors"] == ["valuation"]


def test_light_skips_input_snapshot_full_calls_it(monkeypatch):
    calls: list = []
    _install(monkeypatch, calls)
    rrs.report_readiness("000001.SZ", include_research=False, stock_context=_CTX, light=True)
    assert calls == []  # light 不调 stock_report_input_snapshot(跳重服务扇出)
    rrs.report_readiness("000001.SZ", include_research=False, light=False)
    assert calls == ["000001.SZ"]  # full 调


def test_light_derives_price_from_context_latest_close(monkeypatch):
    _install(monkeypatch, [])
    light = rrs.report_readiness("000001.SZ", include_research=False, stock_context=_CTX, light=True)
    assert light["summary"]["current_price"] == 11.5  # 末位(最新)收盘
    assert light["summary"]["quote_time"] == "2026-06-26"  # 最新 trade_date


def test_full_price_from_input_snapshot(monkeypatch):
    _install(monkeypatch, [])
    full = rrs.report_readiness("000001.SZ", include_research=False, light=False)
    assert full["summary"]["current_price"] == 12.3 and full["summary"]["quote_time"] == "2026-06-26T15:00:00"


def test_light_no_context_price_none(monkeypatch):
    _install(monkeypatch, [])
    light = rrs.report_readiness("000001.SZ", include_research=False, stock_context=None, light=True)
    assert light["summary"]["current_price"] is None and light["summary"]["quote_time"] is None


def test_quote_from_context_helper_edges():
    assert rrs._quote_from_context(None) == (None, None)
    assert rrs._quote_from_context({"quotes": []}) == (None, None)
    assert rrs._quote_from_context({"quotes": [{"close": None, "trade_date": None}]}) == (None, None)
