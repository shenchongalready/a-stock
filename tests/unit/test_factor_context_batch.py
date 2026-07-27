"""③-2 批量预取 · load_stock_contexts_batch 装配 == 单股 _load_stock_context(同输入)。

沙箱证**装配/切片逻辑等价**(喂同一批底层行,批量切片 ctx == 单股 ctx,含复用同一 qfq);批量 SQL vs
单股 SQL 的真库 byte 等价是 Codex 差分台门。compute_factor_snapshot 的 stock_context 参:传入用之、
不传走 _load_stock_context(单股端点/portfolio_risk fall-back 不变)。
"""
from __future__ import annotations

from datetime import date

import pytest

from src.services.factor import factor_service
from src.services.factor.factor_parts import context as fctx
from src.services.factor.factor_parts import context_batch as fcb
from src.services.market.price_adjustment_service import adjust_quotes_from_rows

pytestmark = pytest.mark.unit

CODE = "000001.SZ"
QUOTES = [  # DESC(最新在前),如 list_daily_quotes
    {"ts_code": CODE, "trade_date": "2026-06-26", "open": 11.0, "high": 12.0, "low": 10.0, "close": 11.5, "pre_close": 11.0, "pct_chg": 4.5, "vol": 100, "amount": 1000},
    {"ts_code": CODE, "trade_date": "2026-06-25", "open": 10.0, "high": 11.0, "low": 9.5, "close": 11.0, "pre_close": 10.0, "pct_chg": 10.0, "vol": 90, "amount": 900},
]
ADJ = [
    {"ts_code": CODE, "trade_date": "2026-06-26", "adj_factor": 2.0},
    {"ts_code": CODE, "trade_date": "2026-06-25", "adj_factor": 2.0},
]
BASIC = [{"ts_code": CODE, "trade_date": "2026-06-26", "pe_ttm": 15.0, "pb": 1.5, "ps_ttm": 2.0, "turnover_rate": 1.2, "volume_ratio": 1.0}]
FIN = [{"ts_code": CODE, "end_date": "2026-03-31", "roe": 12.0}]
INC = [{"ts_code": CODE, "end_date": "2026-03-31", "revenue": 100.0}, {"ts_code": CODE, "end_date": "2025-12-31", "revenue": 90.0}]
BAL = [{"ts_code": CODE, "end_date": "2026-03-31", "total_assets": 500.0}]
CFS = [{"ts_code": CODE, "end_date": "2026-03-31", "n_cashflow_act": 30.0}]
EVENTS = [{"ts_code": CODE, "id": 7, "final_confidence": 0.8, "impact_direction": "POSITIVE"}]
META = {"name": "测试股", "industry": "银行"}


def test_batch_assembly_equals_single_load_stock_context(monkeypatch):
    # 单股路径:mock 各 per-stock 读 + load_adjusted_quotes(用真 qfq 喂同一行)
    monkeypatch.setattr(fctx, "list_daily_quotes", lambda ts, limit=30: list(QUOTES))
    monkeypatch.setattr(fctx, "list_daily_basic", lambda ts, limit=30: list(BASIC))
    monkeypatch.setattr(fctx, "get_stock_metadata", lambda ts: dict(META))
    monkeypatch.setattr(fctx._FUNDAMENTAL_STORE, "list_financial_indicators", lambda **kwargs: list(FIN))
    monkeypatch.setattr(fctx._FUNDAMENTAL_STORE, "list_income_statements", lambda **kwargs: list(INC))
    monkeypatch.setattr(fctx._FUNDAMENTAL_STORE, "list_balance_sheets", lambda **kwargs: list(BAL))
    monkeypatch.setattr(fctx._FUNDAMENTAL_STORE, "list_cashflow_statements", lambda **kwargs: list(CFS))
    monkeypatch.setattr(fctx, "list_event_impacts", lambda *, ts_code, limit: list(EVENTS))
    monkeypatch.setattr(fctx, "load_adjusted_quotes", lambda ts, limit=260, mode="qfq": adjust_quotes_from_rows(ts, quote_rows=list(QUOTES), factor_rows=list(ADJ), mode=mode))
    as_of = date(2026, 7, 23)
    ctx_single = fctx._load_stock_context(CODE, as_of_date=as_of)

    # 批量路径:mock 各批量读返回同一行(真 adjust_quotes_from_rows 在内运行)
    monkeypatch.setattr(fcb, "_batch_daily_quotes", lambda codes: {CODE: list(QUOTES)})
    monkeypatch.setattr(fcb, "_batch_daily_basic", lambda codes: {CODE: list(BASIC)})
    monkeypatch.setattr(fcb, "_batch_adj_factors", lambda codes: {CODE: list(ADJ)})
    fund = {"financial_indicators": FIN, "income_statements": INC, "balance_sheets": BAL, "cashflow_statements": CFS}
    monkeypatch.setattr(
        fcb,
        "_batch_fundamentals",
        lambda codes, table, limit, **kwargs: {CODE: list(fund[table])},
    )
    monkeypatch.setattr(fcb, "_batch_event_impacts", lambda codes: {CODE: list(EVENTS)})
    monkeypatch.setattr(fcb, "get_stock_metadata_map", lambda codes: {CODE: dict(META)})
    ctx_batch = fcb.load_stock_contexts_batch([CODE], as_of_date=as_of)[CODE]

    # 装配等价:批量切片 ctx == 单股 ctx(逐键)
    assert ctx_batch == ctx_single
    # 关键键抽样(daily_basic=首行、financial=首行、quotes=qfq 调整后链)
    assert ctx_batch["daily_basic"] == BASIC[0]
    assert ctx_batch["financial"] == FIN[0]
    assert ctx_batch["incomes"] == INC and ctx_batch["recent_impacts"] == EVENTS
    assert ctx_batch["quotes"] == ctx_single["quotes"]
    assert ctx_batch["price_adjustment"]["adjusted"] is True


def test_empty_codes_returns_empty(monkeypatch):
    assert fcb.load_stock_contexts_batch([]) == {}


def test_missing_rows_assemble_honest_empty(monkeypatch):
    # 某 code 批量无行 → daily_basic/financial={}、列表 [](与 _load_stock_context 缺数据同口径)
    monkeypatch.setattr(fcb, "_batch_daily_quotes", lambda codes: {})
    monkeypatch.setattr(fcb, "_batch_daily_basic", lambda codes: {})
    monkeypatch.setattr(fcb, "_batch_adj_factors", lambda codes: {})
    monkeypatch.setattr(fcb, "_batch_fundamentals", lambda codes, table, limit, **kwargs: {})
    monkeypatch.setattr(fcb, "_batch_event_impacts", lambda codes: {})
    monkeypatch.setattr(fcb, "get_stock_metadata_map", lambda codes: {})
    ctx = fcb.load_stock_contexts_batch(["999999.SZ"])["999999.SZ"]
    assert ctx["daily_basic"] == {} and ctx["financial"] == {}
    assert ctx["incomes"] == [] and ctx["balances"] == [] and ctx["cashflows"] == [] and ctx["recent_impacts"] == []
    assert ctx["quotes"] == []


# ---- compute_factor_snapshot stock_context 参 ------------------------------------- #
def _ctx():
    return {
        "basic": {"name": "x", "industry": "y"},
        "daily_basic": {"pe_ttm": 15.0, "pb": 1.5, "ps_ttm": 2.0, "turnover_rate": 1.2, "volume_ratio": 1.0, "trade_date": "2026-06-26"},
        "quotes": [{"close": 10.0 + i * 0.05, "trade_date": f"2026-05-{(i % 28) + 1:02d}"} for i in range(120)],
        "price_adjustment": {"adjusted": False, "mode": "raw", "adj_factor_samples": [], "missing_factor_count": 0},
        "financial": {}, "incomes": [], "balances": [], "cashflows": [], "recent_impacts": [],
    }


@pytest.fixture
def _isolate(monkeypatch):
    monkeypatch.setattr(factor_service, "compute_market_regime", lambda: {"dynamic_weights": factor_service.FACTOR_WEIGHTS, "latest_trade_date": "2026-06-26"})
    monkeypatch.setattr(factor_service, "tradable_snapshot", lambda *a, **k: {"ts_code": "X", "is_tradable": True})
    monkeypatch.setattr(factor_service, "factor_science_predictive_evidence_for_factor", lambda *a, **k: None)
    monkeypatch.setattr(factor_service, "factor_science_predictive_evidence_payload", lambda *a, **k: {})


def test_passed_stock_context_skips_load(monkeypatch, _isolate):
    calls = {"n": 0}

    def spy(ts):
        calls["n"] += 1
        return _ctx()

    monkeypatch.setattr(factor_service, "_load_stock_context", spy)
    snap = factor_service.compute_factor_snapshot(CODE, persist=False, stock_context=_ctx())
    assert calls["n"] == 0 and snap["ts_code"] == CODE  # 传入 → 不调 _load_stock_context


def test_missing_stock_context_falls_back_to_load(monkeypatch, _isolate):
    calls = {"n": 0}

    def spy(ts):
        calls["n"] += 1
        return _ctx()

    monkeypatch.setattr(factor_service, "_load_stock_context", spy)
    factor_service.compute_factor_snapshot(CODE, persist=False)  # 不传
    assert calls["n"] == 1  # seam 保留:回退单股
