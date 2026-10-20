"""观测性维 O-B(2026-07-14):llm_usage_budget_summary 治理态诚实三态。

修前预算全未配显空洞 OK=把「未配置」伪装「受控」(诚实红线);governance_state 三态
additive(status 原值域/触顶逻辑不动)。
"""

from __future__ import annotations

import pytest

import src.infrastructure.llm_usage_meter as meter

pytestmark = pytest.mark.unit

_PRICE_TABLE = {"m1": {"per_1k_prompt": 0.01, "per_1k_completion": 0.02}}


def _stub_queries(monkeypatch: pytest.MonkeyPatch, *, exceeded: int = 0, cost: float = 0.0) -> None:
    # 沿革:B-P0-4(2026-07-16)today/features/recent 三条合一条 bundle(GROUPING SETS+
    # recent 段)→ stub 改喂 agg 全局行(is_total=1);治理三态断言意图零变。
    monkeypatch.setattr(
        meter,
        "fetch_all",
        lambda *a, **k: [
            {"section": "agg", "ord": None, "feature": None, "is_total": 1, "call_count": 10, "budget_exceeded_count": exceeded, "unknown_cost_count": 0, "cost_est_sum": cost},
        ],
    )


def _set_governance(monkeypatch: pytest.MonkeyPatch, *, prices: dict, per_day: float) -> None:
    monkeypatch.setattr(meter.cfg, "LLM_COST_MODEL_PRICES", prices)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_DAY", per_day)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_USER_DAY", 0.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_FEATURE_DAY", 0.0)


def test_state1_no_price_table_is_cost_invisible(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_queries(monkeypatch)
    _set_governance(monkeypatch, prices={}, per_day=0.0)
    out = meter.llm_usage_budget_summary()
    assert out["governance_state"] == "COST_INVISIBLE"
    assert "成本不可见" in out["governance_label"]
    assert out["status"] == "OK"  # status 原值域不动(additive·诚实态由新字段承载)


def test_state2_prices_without_budget_is_no_enforcement(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_queries(monkeypatch)
    _set_governance(monkeypatch, prices=_PRICE_TABLE, per_day=0.0)
    out = meter.llm_usage_budget_summary()
    assert out["governance_state"] == "NO_ENFORCEMENT"
    assert "无硬拦预算" in out["governance_label"]


def test_cost_precision_honesty_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    # O-B 增补:价表已配 → cost_precision=estimate_base + note 非空(量级参考非账单实值);
    # 价表空(COST_INVISIBLE)→ 双 null(无成本可标)
    _stub_queries(monkeypatch)
    _set_governance(monkeypatch, prices=_PRICE_TABLE, per_day=0.0)
    configured = meter.llm_usage_budget_summary()
    assert configured["cost_precision"] == "estimate_base"
    assert configured["cost_precision_note"]

    _set_governance(monkeypatch, prices={}, per_day=0.0)
    invisible = meter.llm_usage_budget_summary()
    assert invisible["cost_precision"] is None
    assert invisible["cost_precision_note"] is None


def test_state3_budget_configured_is_enforced_with_existing_status(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_queries(monkeypatch, exceeded=0, cost=1.0)
    _set_governance(monkeypatch, prices=_PRICE_TABLE, per_day=100.0)
    ok = meter.llm_usage_budget_summary()
    assert ok["governance_state"] == "ENFORCED"
    assert ok["status"] == "OK"

    _stub_queries(monkeypatch, exceeded=2, cost=1.0)
    warn = meter.llm_usage_budget_summary()
    assert warn["governance_state"] == "ENFORCED"
    assert warn["status"] == "WARN"  # 触顶逻辑不动
