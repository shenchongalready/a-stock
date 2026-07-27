from __future__ import annotations

from decimal import Decimal

import pytest

from src.infrastructure import llm_usage_meter as meter
from src.infrastructure.tenant_context import DB_ROLE_BYPASS, current_db_role


pytestmark = pytest.mark.unit


def test_estimate_llm_cost_uses_configured_model_prices() -> None:
    result = meter.estimate_llm_cost(
        model="gpt-priced",
        prompt_tokens=1500,
        completion_tokens=500,
        price_table={"gpt-priced": {"per_1k_prompt": 0.01, "per_1k_completion": 0.03}},
    )

    assert result["token_status"] == "KNOWN"
    assert result["cost_status"] == "ESTIMATED"
    assert result["cost_est"] == Decimal("0.030")


def test_estimate_llm_cost_marks_unknown_when_tokens_missing_or_price_missing() -> None:
    missing_tokens = meter.estimate_llm_cost(
        model="gpt-priced",
        prompt_tokens=None,
        completion_tokens=500,
        price_table={"gpt-priced": {"per_1k_prompt": 0.01, "per_1k_completion": 0.03}},
    )
    missing_price = meter.estimate_llm_cost(
        model="gpt-unpriced",
        prompt_tokens=100,
        completion_tokens=50,
        price_table={},
    )

    assert missing_tokens == {"token_status": "UNKNOWN", "cost_status": "UNKNOWN", "cost_est": None}
    assert missing_price == {"token_status": "KNOWN", "cost_status": "UNKNOWN", "cost_est": None}


def test_record_llm_usage_persists_metering_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        meter.cfg,
        "LLM_COST_MODEL_PRICES",
        {"gpt-priced": {"per_1k_prompt": 0.01, "per_1k_completion": 0.03}},
    )

    def fake_fetch_one_returning(sql: str, params: dict):
        captured["sql"] = sql
        captured["params"] = params
        return {"id": 1, **params}

    monkeypatch.setattr(meter, "fetch_one_returning", fake_fetch_one_returning)

    row = meter.record_llm_usage(
        feature="stock_analysis",
        provider="llm.example",
        model="gpt-priced",
        usage={"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200},
        status="OK",
        latency_ms=321,
        context={"user_id": 7, "task_type": "report.stock_analysis", "ts_code": "000001.SZ", "metadata": {"safe": True}},
    )

    params = captured["params"]
    assert "INSERT INTO llm_usage_records" in str(captured["sql"])
    assert params["feature"] == "stock_analysis"
    assert params["provider"] == "llm.example"
    assert params["model"] == "gpt-priced"
    assert params["prompt_tokens"] == 1000
    assert params["completion_tokens"] == 200
    assert params["total_tokens"] == 1200
    assert params["token_status"] == "KNOWN"
    assert params["cost_status"] == "ESTIMATED"
    assert params["cost_est"] == Decimal("0.016")
    assert params["ts_code"] == "000001.SZ"
    assert params["user_id"] == 7
    assert params["task_type"] == "report.stock_analysis"
    assert params["status"] == "OK"
    assert params["latency_ms"] == 321
    assert row and row["id"] == 1


def test_record_llm_usage_unknown_token_branch_does_not_invent_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        meter.cfg,
        "LLM_COST_MODEL_PRICES",
        {"gpt-priced": {"per_1k_prompt": 0.01, "per_1k_completion": 0.03}},
    )
    monkeypatch.setattr(
        meter,
        "fetch_one_returning",
        lambda sql, params: captured.setdefault("params", params) or {"id": 2},
    )

    meter.record_llm_usage(
        feature="news_theme",
        provider="llm.example",
        model="gpt-priced",
        usage={"total_tokens": 99},
        status="OK",
        context={},
    )

    params = captured["params"]
    assert params["prompt_tokens"] is None
    assert params["completion_tokens"] is None
    assert params["total_tokens"] == 99
    assert params["token_status"] == "UNKNOWN"
    assert params["cost_status"] == "UNKNOWN"
    assert params["cost_est"] is None


def test_check_llm_budget_default_unlimited_does_not_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_DAY", 0.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_USER_DAY", 0.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_FEATURE_DAY", 0.0)
    monkeypatch.setattr(meter, "fetch_one", lambda *args, **kwargs: pytest.fail("unlimited budget must not query"))

    result = meter.check_llm_budget(feature="stock_analysis", user_id=7)

    assert result["allowed"] is True
    assert result["reason"] is None


def test_check_llm_budget_blocks_when_scope_limit_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_DAY", 0.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_USER_DAY", 1.5)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_FEATURE_DAY", 0.0)
    monkeypatch.setattr(
        meter,
        "fetch_one",
        lambda sql, params: {"total_cost": "2.0", "user_cost": "1.5", "feature_cost": "0.2"},
    )

    result = meter.check_llm_budget(feature="stock_analysis", user_id=7)

    assert result["allowed"] is False
    assert result["scope"] == "per_user_day"
    assert "LLM budget exceeded" in result["reason"]


def test_check_llm_budget_queries_usage_with_bypass_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_DAY", 1.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_USER_DAY", 0.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_FEATURE_DAY", 0.0)
    seen: dict[str, object] = {}

    def fake_fetch_one(sql: str, params: dict):
        seen["role"] = current_db_role()
        seen["params"] = params
        return {"total_cost": "0.2", "user_cost": "0.1", "feature_cost": "0.2"}

    monkeypatch.setattr(meter, "fetch_one", fake_fetch_one)

    result = meter.check_llm_budget(feature="stock_analysis", user_id=7)

    assert result["allowed"] is True
    assert seen["role"] == DB_ROLE_BYPASS
    assert seen["params"] == {"feature": "stock_analysis", "user_id": 7}


def test_llm_usage_budget_summary_reports_totals_features_and_budget_status(monkeypatch: pytest.MonkeyPatch) -> None:
    # 沿革:B-P0-4(2026-07-16)today/features/recent 三条同表查询合一条(GROUPING SETS 聚合
    # 两组 + recent 明细段 UNION ALL)→ mock 改喂 bundle 行;断言意图零变(WARN/today/
    # features/recent/BYPASS 角色)。
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_DAY", 1.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_USER_DAY", 0.0)
    monkeypatch.setattr(meter.cfg, "LLM_COST_BUDGET_PER_FEATURE_DAY", 0.0)
    seen_roles: list[str | None] = []
    seen_sql: list[str] = []

    def fake_fetch_all(sql: str, params=None):
        seen_roles.append(current_db_role())
        seen_sql.append(sql)
        return [
            {"section": "agg", "ord": None, "feature": None, "is_total": 1, "call_count": 3, "budget_exceeded_count": 1, "unknown_cost_count": 1, "cost_est_sum": "1.2"},
            {"section": "agg", "ord": None, "feature": "stock_analysis", "is_total": 0, "call_count": 2, "budget_exceeded_count": 1, "unknown_cost_count": 1, "cost_est_sum": "1.2"},
            {"section": "recent", "ord": 1, "feature": "stock_analysis", "occurred_at": "2026-06-19T00:00:00+00:00", "status": "BUDGET_EXCEEDED", "model": None, "user_id": None, "cost_est": None, "cost_status": None, "error_class": None},
        ]

    monkeypatch.setattr(meter, "fetch_all", fake_fetch_all)

    result = meter.llm_usage_budget_summary(hours=24)

    assert result["status"] == "WARN"
    assert result["today"]["call_count"] == 3
    assert result["today"]["budget_exceeded_count"] == 1
    assert result["today"]["cost_est"] == 1.2
    assert result["features"][0]["feature"] == "stock_analysis"
    assert result["recent_budget_exceeded"][0]["status"] == "BUDGET_EXCEEDED"
    assert result["budget_touched"] is True
    assert seen_roles and all(role == DB_ROLE_BYPASS for role in seen_roles)
    assert len(seen_sql) == 1 and "GROUPING SETS" in seen_sql[0]  # ★三条→一条(B-P0-4 收敛钉)
