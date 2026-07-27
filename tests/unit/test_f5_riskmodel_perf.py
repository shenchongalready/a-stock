"""perf F5 修车第二批(口径裁 A·2026-07-10):①return_panel 改读物化+连续交易日过滤
②exposure dates 派生 ③context LATERAL→批量 ROW_NUMBER。真库 EXPLAIN/diff gate 归 Codex;
此处钉 SQL 机制真相 + 逻辑等价。"""
from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from sqlalchemy import text as sa_text

pytestmark = pytest.mark.unit


# ─────────────── 修①:物化读 + 连续交易日过滤 ───────────────

def _capture_panels_sql(monkeypatch, rows):
    import src.repositories.risk_model_repository_parts.factor_returns as fr

    captured: dict[str, Any] = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"], captured["params"] = sql, params or {}
        return rows

    monkeypatch.setattr(fr, "fetch_all", fake_fetch_all)
    out = fr.load_fast_return_panels_between(start_date=date(2026, 6, 1), end_date=date(2026, 6, 30))
    return captured, out


def test_f5_fix1_reads_materialized_with_consecutive_filter(monkeypatch):
    captured, _ = _capture_panels_sql(monkeypatch, [])
    sql = captured["sql"]
    assert "FROM daily_returns d" in sql  # 物化读(个股 ret 源)
    assert "market_returns" not in sql  # 回炉:不读 market_returns 物化(其含 Case-B 行聚合·diff gate 抓)
    for hypertable in ("ts_daily_quotes", "ts_adj_factors", "ts_daily_basic"):
        assert hypertable not in sql, f"仍扫超表 {hypertable}(233s 路径复活)"
    # 连续交易日过滤:上一自身交易日 == 上一市场交易日(恰剔停牌跨日 Case-B 行)
    assert "r.prev_own_date = od.prev_trade_date" in sql
    assert "r.ret IS NOT NULL" in sql  # 首日 LAG NULL 行剔除(=旧 prev join 失败)
    # market_ret 回炉:在连续过滤后行集上按旧公式原样聚合(权重=total_mv·与个股 ret 同一行集)
    assert "SUM(ret * total_mv) / NULLIF(SUM(total_mv), 0)" in sql
    assert "FROM filtered" in sql and "market AS" in sql  # market 聚合源=filtered(同一过滤集)
    assert "total_mv > 0" in sql  # 旧 WHERE total_mv IS NOT NULL AND >0 原样
    # 窗口边界:装载下界=窗内首市场日的前一市场交易日(首窗日 prev 在窗外·防漏剔)
    assert "COALESCE(MIN(prev_trade_date)" in sql and "BETWEEN :start_date AND :end_date" in sql
    binds = set(sa_text(sql).compile().params.keys())
    assert binds == {"start_date", "end_date"}  # 无 stray 绑定(BINDPARAM 纪律)


def test_f5_fix1_grouping_shape_unchanged(monkeypatch):
    d1, d2 = date(2026, 6, 2), date(2026, 6, 3)
    rows = [
        {"trade_date": d1, "ts_code": "000001.sz", "ret": 0.01, "market_ret": 0.002, "excess_ret": 0.008},
        {"trade_date": d2, "ts_code": "600519.SH", "ret": -0.01, "market_ret": 0.001, "excess_ret": -0.011},
        {"trade_date": None, "ts_code": "BAD", "ret": 0.0, "market_ret": 0.0, "excess_ret": 0.0},  # 防御行照旧丢
    ]
    _, out = _capture_panels_sql(monkeypatch, rows)
    assert set(out) == {d1, d2}
    assert out[d1]["as_of"] == d1.isoformat() and out[d1]["total_count"] == 1
    assert out[d1]["rows"][0]["ts_code"] == "000001.SZ"  # upper 口径保持
    assert out[d2]["rows"][0]["excess_ret"] == -0.011


# ─────────────── 修②:dates 派生(旧全窗扫读点退役) ───────────────

def test_f5_fix2_compute_no_longer_calls_exposure_dates():
    import inspect

    import src.services.factor.risk_model_service_parts.compute as compute

    src = inspect.getsource(compute.evaluate_risk_model_validation_window)
    code = "\n".join(line.split("#")[0] for line in src.splitlines())  # 剥注释(修复注释里描述旧读点属正当)
    assert "factor_exposure_dates" not in code  # 派生替代(行为回归由既有两测哨兵钉)
    assert "sorted(exposure_rows_by_date)" in code


def test_f5_fix2_derived_dates_equal_old_query_semantics():
    # 派生式 sorted(dict-keys) == 旧查询(SELECT DISTINCT trade_date ... ORDER BY trade_date)对同数据的结果
    rows = [
        {"trade_date": date(2026, 6, 3)}, {"trade_date": date(2026, 6, 1)},
        {"trade_date": date(2026, 6, 1)}, {"trade_date": date(2026, 6, 2)},
    ]
    by_date: dict[date, list] = {}
    for row in rows:
        by_date.setdefault(row["trade_date"], []).append(row)
    derived = sorted(by_date)
    old_query_result = sorted({r["trade_date"] for r in rows})  # DISTINCT + ORDER BY 语义
    assert derived == old_query_result == [date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3)]


# ─────────────── 修③:LATERAL → 批量 ROW_NUMBER(tie-break 逐位同) ───────────────

def test_f5_fix3_context_between_batched(monkeypatch):
    import src.repositories.risk_model_repository_parts.factor_exposures as fe

    captured: dict[str, Any] = {}

    def fake_fetch_all(sql, params=None):
        captured["sql"], captured["params"] = sql, params or {}
        return []

    monkeypatch.setattr(fe, "fetch_all", fake_fetch_all)
    fe.load_exposure_panel_context_between(start_date=date(2026, 6, 1), end_date=date(2026, 6, 30))
    sql = captured["sql"]
    assert "LATERAL" not in sql  # 132 万次逐行探测退役
    assert "ROW_NUMBER() OVER" in sql and "WHERE rn = 1" in sql
    # tie-break 三键与原 LATERAL ORDER BY ... LIMIT 1 逐位同(industry_membership tie-break 命门)
    assert "ORDER BY im.in_date DESC, im.industry_code, im.source" in sql
    assert "LEFT JOIN industry_membership" in sql  # 无行业行保留(空行 rn=1·与 ON TRUE 同)
    assert "im.in_date <= b.trade_date" in sql and "im.out_date > b.trade_date" in sql  # as-of 区间谓词不变
    binds = set(sa_text(sql).compile().params.keys())
    assert binds == {"start_date", "end_date"}


def test_f5_fix3_single_asof_lateral_untouched():
    # 单日版 context(小面)不在本车范围——防误伤断言
    from pathlib import Path

    t = Path("src/repositories/risk_model_repository_parts/factor_exposures.py").read_text(encoding="utf-8")
    assert t.count("LEFT JOIN LATERAL") == 1  # 仅剩单日版
