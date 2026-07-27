"""BE-HANDOFF-013 Batch A1 · 6 项字段补(A 型纯逻辑、无真库)。逐项独立守卫,重点盯诚实口径。"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit


# ─────────────── ⑭ 因子 grade(score 分档、阈值 config 化) ───────────────
from src.services.factor.factor_parts.primitives import _factor, _score_grade


@pytest.mark.parametrize(
    "score,grade",
    [(90, "A"), (75, "A"), (74.9, "B"), (50, "B"), (49.9, "C"), (25, "C"), (24.9, "D"), (0, "D"), (None, None)],
)
def test_factor_grade_buckets(score, grade):
    assert _score_grade(score) == grade


def test_factor_row_includes_grade():
    row = _factor(key="valuation", label="估值", category="fundamental", score=80.0, evidence={})
    assert row["grade"] == "A" and row["score"] == 80.0
    # None 分 → grade None(诚实缺档、不臆造)
    assert _factor(key="k", label="l", category="c", score=None, evidence={})["grade"] is None


def test_factor_grade_thresholds_are_config_driven():
    from src.config import factor_anchors as anchors

    assert (anchors.FACTOR_GRADE_A_MIN, anchors.FACTOR_GRADE_B_MIN, anchors.FACTOR_GRADE_C_MIN) == (75.0, 50.0, 25.0)


# ─────────────── ⑥ 逐标的 TCA 明细(透传行级、不改算法) ───────────────
from src.services.portfolio.portfolio_advisory_tca import _estimate


def test_tca_estimate_exposes_row_level_tca():
    snapshot = {
        "as_of": "2026-06-30",
        "rows": [
            {"ts_code": "000001.SZ", "status": "ok", "components": {"spread": {"status": "ok", "cost": 0.001}}},
            {"ts_code": "600000.SH", "status": "ok", "components": {"impact": {"status": "ok", "cost": 0.002}}},
        ],
    }
    result = _estimate(snapshot, aum_basis="nav")
    assert result["tca"] == [
        {"ts_code": "000001.SZ", "components": {"spread": {"status": "ok", "cost": 0.001}}},
        {"ts_code": "600000.SH", "components": {"impact": {"status": "ok", "cost": 0.002}}},
    ]
    # 汇总仍在、算法未变
    assert result["total_cost"] == pytest.approx(0.003) and result["components"] == {"spread": 0.001, "impact": 0.002}


def test_tca_estimate_empty_rows_empty_tca():
    result = _estimate({"as_of": "2026-06-30", "rows": []}, aum_basis="nav")
    assert result["tca"] == [] and result["status"] == "insufficient"


# ─────────────── ⑨ decision-journal verdict/compliance(诚实分档) ───────────────
from src.services.ops import decision_journal_service as dj


@pytest.mark.parametrize(
    "ratio,verdict",
    [(0.12, "win"), (-0.05, "loss"), (0, "flat"), (None, "pending"), ("bad", "pending")],
)
def test_verdict_honest_buckets(ratio, verdict):
    assert dj._verdict(ratio) == verdict


def test_decision_journal_adds_compliance_and_per_entry_verdict(monkeypatch):
    monkeypatch.setattr(dj, "fetch_one", lambda sql, params: {"total_plans": 4, "filled_plans": 2, "profitable_filled_plans": 1, "avg_realized_pnl": 0.03})
    fetch_all_results = [
        [{"ts_code": "000001.SZ", "total_plans": 2}],  # by_symbol
        [  # recent
            {"id": 1, "ts_code": "000001.SZ", "realized_pnl_ratio": 0.2},
            {"id": 2, "ts_code": "600000.SH", "realized_pnl_ratio": -0.1},
            {"id": 3, "ts_code": "000002.SZ", "realized_pnl_ratio": None},
        ],
    ]
    monkeypatch.setattr(dj, "fetch_all", lambda sql, params: fetch_all_results.pop(0))

    out = dj.decision_journal(1)
    assert out["compliance"] == pytest.approx(0.5)  # adoption_rate = filled/total = 2/4
    assert out["summary"]["adoption_rate"] == pytest.approx(0.5)
    assert [r["verdict"] for r in out["recent"]] == ["win", "loss", "pending"]


# ─────────────── ① orderbook 端点(诚实标 L1、空态透传) ───────────────
from src.api import quote_routes


def test_orderbook_endpoint_labels_l1_and_passes_through(monkeypatch):
    monkeypatch.setattr(quote_routes, "fetch_orderbook", lambda ts_code: {"ts_code": ts_code.upper(), "bids": [], "asks": [], "source": "qt.gtimg.cn (Level-1 五档)", "fetched_at": "2026-06-30T10:00:00"})
    resp = quote_routes.orderbook_api("600000.sh")
    data = resp["data"]
    assert data["level"] == "L1_five_tier"  # 诚实标 L1、非 L2 逐笔
    assert data["source"] == "qt.gtimg.cn (Level-1 五档)" and data["fetched_at"] == "2026-06-30T10:00:00"


def test_orderbook_endpoint_empty_state_stays_honest(monkeypatch):
    monkeypatch.setattr(quote_routes, "fetch_orderbook", lambda ts_code: {"ts_code": ts_code.upper(), "error": "empty quote", "fetched_at": "2026-06-30T10:00:00"})
    data = quote_routes.orderbook_api("600000.SH")["data"]
    assert data["error"] == "empty quote" and data["level"] == "L1_five_tier"  # 空态诚实透传、仍标口径


# ─────────────── ⑰ 热度榜 industry(批量 join、防 N+1) ───────────────
from src.services.providers import ths_hot_service as ths


def test_attach_industry_batches_single_query_no_n_plus_1(monkeypatch):
    calls = {"n": 0}

    def fake_fetch_all(sql, params):
        calls["n"] += 1
        assert "ts_code = ANY(:ts_codes)" in sql  # 批量单查
        return [{"ts_code": "000001.SZ", "industry": "银行"}, {"ts_code": "600000.SH", "industry": "银行"}]

    monkeypatch.setattr(ths, "fetch_all", fake_fetch_all)
    items = [{"ts_code": "000001.sz", "name": "A"}, {"ts_code": "600000.SH", "name": "B"}, {"ts_code": "000002.SZ", "name": "C"}]
    out = ths.attach_industry(items)
    assert calls["n"] == 1  # 3 项仅 1 次查询、无 per-item N+1
    assert out[0]["industry"] == "银行" and out[1]["industry"] == "银行"
    assert out[2]["industry"] is None  # 查不到 → 诚实 None


def test_attach_industry_passthrough_without_ts_code(monkeypatch):
    monkeypatch.setattr(ths, "fetch_all", lambda sql, params: (_ for _ in ()).throw(AssertionError("无 ts_code 不该查库")))
    items = [{"name": "银行", "hot_score": 100}]  # 行业/概念榜条目无 ts_code
    assert ths.attach_industry(items) == items


# ─────────────── ㉑ daily-quotes 批量端点(≤50 上限、批量) ───────────────
from src.api import market_routes


def _market_client(monkeypatch, cap):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    def fake_batch(codes):
        cap["codes"] = codes
        return {c: {"ts_code": c, "close": 10.0} for c in codes}

    monkeypatch.setattr(market_routes, "latest_daily_quote_by_codes", fake_batch)
    app = FastAPI()
    app.include_router(market_routes.router)
    return TestClient(app)


def test_daily_quotes_batch_passthrough_and_dedup(monkeypatch):
    cap: dict = {}
    client = _market_client(monkeypatch, cap)
    r = client.get("/market/daily-quotes/batch?ts_codes=600000.sh,000001.SZ,600000.SH")
    assert r.status_code == 200
    assert cap["codes"] == ["600000.SH", "000001.SZ"]  # 大写归一 + 去重
    assert set(r.json()["data"].keys()) == {"600000.SH", "000001.SZ"}


def test_daily_quotes_batch_rejects_over_50_and_empty(monkeypatch):
    client = _market_client(monkeypatch, {})
    over = ",".join(f"{i:06d}.SZ" for i in range(51))
    assert client.get(f"/market/daily-quotes/batch?ts_codes={over}").status_code == 400  # >50 防滥用
    assert client.get("/market/daily-quotes/batch?ts_codes=,,").status_code == 400  # 空
