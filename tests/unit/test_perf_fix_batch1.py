"""perf 修车第一批(2026-07-10·B 型):F11 _quote_span→summary 物化 / F9 归因边界批量+有界回看 /
F10 到期下推+同码 memoize / F13 health 有界并发 / F12 销(已批量·source 断言)。
真库 EXPLAIN 前后 + 结果等价归 Codex;此处钉逻辑等价与机制真相。"""
from __future__ import annotations

import inspect
from datetime import date
from typing import Any

import pytest

pytestmark = pytest.mark.unit


# ─────────────── F11:span 改读 data_coverage_summary ───────────────

def test_f11_quote_span_reads_summary_not_hypertable(monkeypatch):
    import src.services.market.market_signal_coverage_service as msc

    captured: dict[str, Any] = {}

    def fake_fetch_one(sql, params=None):
        captured["sql"], captured["params"] = sql, params or {}
        return {"count": 5000, "symbols": 10, "earliest": date(2021, 1, 4), "latest": date(2026, 7, 9),
                "summary_refreshed_at": date(2026, 7, 10)}

    monkeypatch.setattr(msc, "fetch_one", fake_fetch_one)
    out = msc._quote_span(ts_codes=["000001.SZ"])
    assert "data_coverage_summary" in captured["sql"] and "ts_daily_quotes" not in captured["sql"].replace("'ts_daily_quotes'", "")
    assert "table_name = 'ts_daily_quotes'" in captured["sql"]  # summary 行按源表过滤
    assert "SUM(row_count)" in captured["sql"] and "ANY(:codes)" in captured["sql"]
    assert "trade_date" not in captured["sql"]  # 不再扫 hypertable(无全 chunk 聚合)
    assert (out["count"], out["symbols"]) == (5000, 10)  # 键集与类型口径保持
    assert out["summary_refreshed_at"] is not None  # 滞后可观测


# ─────────────── F9:边界批量 + 有界回看 ───────────────

def _quotes_rows(spec):
    return [{"ts_code": c, "trade_date": d, "close": v} for c, d, v in spec]


def test_f9_closes_for_boundaries_single_query_latest_per_boundary(monkeypatch):
    import src.services.account.account_attribution_service as aas

    calls: list[Any] = []

    def fake_fetch_all(sql, params=None):
        calls.append(sql)
        return _quotes_rows([
            ("000001.SZ", date(2026, 5, 28), 10.0),
            ("000001.SZ", date(2026, 6, 30), 11.0),
            ("600519.SH", date(2026, 5, 29), 1500.0),
        ])

    monkeypatch.setattr(aas, "fetch_all", fake_fetch_all)
    out = aas._closes_for_boundaries(["000001.SZ", "600519.SH"], [date(2026, 5, 30), date(2026, 6, 30)])
    assert len(calls) == 1  # N 边界一次查询(原 per-boundary N+1)
    assert out[date(2026, 5, 30)]["000001.SZ"] == 10.0  # 边界前最近 close
    assert out[date(2026, 6, 30)]["000001.SZ"] == 11.0  # 同日 close 命中
    assert out[date(2026, 5, 30)]["600519.SH"] == 1500.0


def test_f9_lookback_bound_suspended_falls_to_missing(monkeypatch):
    import src.services.account.account_attribution_service as aas

    # 停牌股:最近 close 距边界 61 天(超 _CLOSE_LOOKBACK_DAYS=60)→ 不给价(走既有 missing 路径)
    monkeypatch.setattr(aas, "fetch_all", lambda *_a, **_k: _quotes_rows([("000001.SZ", date(2026, 4, 30), 9.0)]))
    out = aas._closes_for_boundaries(["000001.SZ"], [date(2026, 6, 30)])
    assert out[date(2026, 6, 30)] == {}  # 61 天前的价不冒充现价
    # 窗内(60 天整)则给
    monkeypatch.setattr(aas, "fetch_all", lambda *_a, **_k: _quotes_rows([("000001.SZ", date(2026, 5, 1), 9.0)]))
    out2 = aas._closes_for_boundaries(["000001.SZ"], [date(2026, 6, 30)])
    assert out2[date(2026, 6, 30)]["000001.SZ"] == 9.0


def test_f9_build_holdings_uses_batch(monkeypatch):
    import src.services.account.account_attribution_service as aas

    batch_calls: list[Any] = []
    monkeypatch.setattr(aas, "replay_account_positions", lambda trades: {"A": {"quantity": 100}})
    monkeypatch.setattr(aas, "_cash_as_of", lambda cf, tr, dd: 0.0)

    def fake_batch(codes, boundaries):
        batch_calls.append((tuple(codes), tuple(boundaries)))
        return {d: {"A": 10.0} for d in boundaries}

    monkeypatch.setattr(aas, "_closes_for_boundaries", fake_batch)
    holdings = aas._build_holdings_by_date([], [], [date(2026, 5, 30), date(2026, 6, 30)])
    assert len(batch_calls) == 1  # 全边界一次批量
    assert set(holdings) == {date(2026, 5, 30), date(2026, 6, 30)}
    assert holdings[date(2026, 6, 30)]["A"] == pytest.approx(1.0)


# ─────────────── F10:到期下推 + 同码 memoize ───────────────

def test_f10_due_filter_pushed_to_sql():
    import src.services.ops.recommendation_service as rec

    src = inspect.getsource(rec.evaluate_recommendations)
    assert "recommended_at AT TIME ZONE 'Asia/Shanghai'" in src
    assert "GREATEST(COALESCE(horizon_days, 30), 0)" in src  # SQL/Python 同为上海业务日+非负 horizon
    assert "adjusted_cache" in src  # 同码 memoize


def test_f10_evidence_uses_preloaded_adjusted(monkeypatch):
    import src.services.ops.recommendation_service as rec

    def sentinel(*_a, **_k):  # 预取路径下不许再查库(被调即红)
        raise AssertionError("load_adjusted_quotes called despite preloaded adjusted")

    monkeypatch.setattr(rec, "load_adjusted_quotes", sentinel)
    adjusted = {"rows": [
        {"trade_date": "2026-06-01", "close_adj": 10.0},
        {"trade_date": "2026-07-01", "close_adj": 12.0},
    ]}
    out = rec._recommendation_return_evidence(
        ts_code="000001.SZ", recommended_at=date(2026, 6, 1), horizon_days=30,
        fallback_reference_price=None, adjusted=adjusted,
    )
    assert out["reference_price"] == 10.0 and out["due_price"] == 12.0
    assert out["due_return"] == pytest.approx(0.2) and out["is_due"] is True


# ─────────────── F13:health 有界并发(共享池·序保持) ───────────────

def test_f13_health_check_pooled_order_and_counter(monkeypatch):
    import src.services.data_sync.data_source_health_service as dsh

    fake_sources = [
        {"key": "s1", "label": "S1", "category": "a", "endpoint": "e1", "ping": lambda: {"status": dsh.OK, "latency_ms": 1}},
        {"key": "s2", "label": "S2", "category": "b", "endpoint": "e2", "ping": lambda: {"status": dsh.FAIL, "error_message": "x"}},
        {"key": "s3", "label": "S3", "category": "c", "endpoint": "e3", "ping": lambda: (_ for _ in ()).throw(RuntimeError("boom"))},
    ]
    monkeypatch.setattr(dsh, "SOURCES", fake_sources)
    monkeypatch.setattr(dsh, "_upsert", lambda record, *, status_ok: None)
    out = dsh.run_health_check()
    assert [r["source_key"] for r in out["results"]] == ["s1", "s2", "s3"]  # preserve 序=注册表序
    assert out["summary"]["ok"] == 1 and out["summary"]["fail"] == 2  # crash → FAIL 计入(原语义)
    assert "crashed" in (out["results"][2]["error_message"] or "")


def test_f13_uses_shared_pool_not_bare_executor():
    import src.services.data_sync.data_source_health_service as dsh

    src = inspect.getsource(dsh.run_health_check)
    assert "run_parallel_pool(" in src and "ThreadPoolExecutor" not in src
    assert 'result_order="preserve"' in src


# ─────────────── F12:销(已批量·source 断言防退化) ───────────────

def test_f12_daily_quotes_upsert_batch_path_present():
    from pathlib import Path

    src = Path("src/repositories/timescale_historical_quote_write_mixin.py").read_text(encoding="utf-8")
    assert "jsonb_to_recordset" in src  # task#13 批量路径在(F12=已批量·销)


# ─────────────── B2(并车):盘前总盈亏比口径统一 hero(成本基准) ───────────────

def test_b2_total_pnl_ratio_cost_based_matches_hero():
    import src.workflows.premarket_workflow as pw

    # 亏损组合:quantity 10 × avg_cost 10 = 成本 100;现价 9 → 市值 90·浮盈 -10
    state = {"positions": [{"ts_code": "000001.SZ", "stock_name": "A", "quantity": 10,
                            "avg_cost": 10.0, "latest_price": 9.0, "market_value": 90.0,
                            "floating_pnl": -10.0, "floating_pnl_ratio": -0.1}]}
    pw.analyze_portfolio_node(state)
    summary = state["portfolio_summary"]
    hero_ratio = -10.0 / 100.0  # hero 口径:floating_pnl / cost_amount(account_workspace:396/438)
    assert summary["total_floating_pnl_ratio"] == pytest.approx(hero_ratio)  # 旧市值基准=-10/90≈-0.111 打架
    # 成本为 0(市值=浮盈)→ None(同 hero cost_amount 空守卫)
    zero_cost = {"positions": [{"market_value": 5.0, "floating_pnl": 5.0}]}
    pw.analyze_portfolio_node(zero_cost)
    assert zero_cost["portfolio_summary"]["total_floating_pnl_ratio"] is None
