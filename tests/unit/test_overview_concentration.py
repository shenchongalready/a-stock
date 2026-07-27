"""组合集中度下沉 · top1/top3/hhi 进基础 account_overview(个股聚合口径)、analysis_overview 复用不重算。无真库。"""
from __future__ import annotations

from decimal import Decimal

import pytest

from src.services.account import account_workspace_service as aws

pytestmark = pytest.mark.unit


def _pos(ts_code, mv, *, account_id=1, qty=100):
    return {
        "ts_code": ts_code, "stock_name": ts_code, "quantity": qty, "avg_cost": 1,
        "market_value": mv, "floating_pnl": 0, "latest_price": None, "price_source": "stored",
        "quote_time": None, "account_id": account_id, "account_name": f"acc{account_id}", "cash_balance": 0,
        "industry": "银行",
    }


def _patch(monkeypatch, positions):
    monkeypatch.setattr(aws, "list_accounts", lambda uid: [{"id": 1, "account_name": "acc1", "cash_balance": 0}, {"id": 2, "account_name": "acc2", "cash_balance": 0}])
    monkeypatch.setattr(aws, "list_positions", lambda *a, **k: positions)
    monkeypatch.setattr(aws, "latest_daily_quote_by_codes", lambda codes: {})


def test_single_holding_top1_is_100pct(monkeypatch):
    _patch(monkeypatch, [_pos("600000.SH", 1000)])
    out = aws.account_overview(1)
    assert float(out["top1_weight"]) == 1.0 and float(out["top3_weight"]) == 1.0 and float(out["hhi"]) == 1.0


def test_two_holdings_concentration(monkeypatch):
    _patch(monkeypatch, [_pos("600000.SH", 600), _pos("000001.SZ", 400)])
    out = aws.account_overview(1)
    assert float(out["top1_weight"]) == 0.6  # 最大股权重
    assert float(out["top3_weight"]) == 1.0
    assert float(out["hhi"]) == pytest.approx(0.52)  # 0.6²+0.4²


def test_concentration_aggregates_same_stock_across_accounts(monkeypatch):
    # 同股跨 2 账户合并算(600+400=1000),非 per-position。B=1000 → 两股各 0.5。
    _patch(monkeypatch, [_pos("600000.SH", 600, account_id=1), _pos("600000.SH", 400, account_id=2), _pos("000001.SZ", 1000)])
    out = aws.account_overview(1)
    assert out["position_count"] == 2  # 聚合成 2 股
    assert float(out["top1_weight"]) == 0.5
    assert float(out["hhi"]) == pytest.approx(0.5)  # 聚合口径 0.5²+0.5²=0.5(per-position 会是 0.38)


def test_empty_positions_concentration_is_none(monkeypatch):
    _patch(monkeypatch, [])
    out = aws.account_overview(1)
    assert out["top1_weight"] is None and out["top3_weight"] is None and out["hhi"] is None


def test_analysis_overview_reuses_overview_not_recompute(monkeypatch):
    # analysis_overview 的 top1/hhi 应 == overview(聚合口径),证复用、非 per-position 重算。
    _patch(monkeypatch, [_pos("600000.SH", 600, account_id=1), _pos("600000.SH", 400, account_id=2), _pos("000001.SZ", 1000)])
    monkeypatch.setattr(aws, "list_cash_flows", lambda *a, **k: [])
    ov = aws.account_overview(1)
    an = aws.account_analysis_overview(1)
    assert an["top1_weight"] == ov["top1_weight"] and an["hhi"] == ov["hhi"] and an["top3_weight"] == ov["top3_weight"]
    assert float(an["hhi"]) == pytest.approx(0.5)  # 聚合口径,非 per-position 的 0.38
