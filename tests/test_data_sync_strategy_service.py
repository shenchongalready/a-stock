from __future__ import annotations

from datetime import date, datetime

import pytest

from src.infrastructure.postgres import postgres_health
from src.services.data_sync.task_handlers import known_task_types
from src.services.data_sync.data_sync_strategy_service import (
    DATASET_POLICIES,
    build_data_backfill_plan,
    build_data_sync_strategy_audit,
    list_dataset_policies,
    _classify,
)
from src.services.data_sync.data_catchup_plan_service import build_data_catchup_plan
from src.services.data_sync.data_incremental_schedule_service import build_postmarket_enrichment_decision
from src.services.data_sync import data_incremental_schedule_service
from src.services.fundamental import fundamental_incremental_service
from src.services.market import market_backfill_service


def test_data_sync_strategy_registry_contains_core_datasets() -> None:
    policies = {item["key"]: item for item in list_dataset_policies()}

    for key in (
        "daily_quotes",
        "daily_basic",
        "adj_factors",
        "financial_indicators",
        "income_statements",
        "balance_sheets",
        "cashflow_statements",
        "stock_fund_flow_daily",
        "ths_hot_stocks",
        "factor_snapshots",
        "event_returns",
    ):
        assert key in policies

    assert policies["daily_quotes"]["default_start_policy"] == "history_baseline_to_today"
    assert policies["daily_quotes"]["incremental_policy"] == "every_trading_day_after_close"
    assert policies["income_statements"]["freshness_sla"] == "quarterly_220_days"
    assert policies["ths_hot_stocks"]["history_backfill"] is False
    assert policies["ths_hot_stocks"]["can_reconstruct_history"] is False


@pytest.mark.slow
def test_data_sync_strategy_audit_uses_daily_quote_baseline_when_postgres_available() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    audit = build_data_sync_strategy_audit()

    assert audit["history_baseline"]["source_table"] == "ts_daily_quotes"
    assert audit["history_baseline"]["dynamic"] is True
    assert "MIN(ts_daily_quotes.trade_date)" in audit["history_baseline"]["rule"]
    assert audit["policy_count"] == len(audit["datasets"])
    assert audit["datasets"]

    by_key = {item["policy"]["key"]: item for item in audit["datasets"]}
    assert by_key["daily_quotes"]["policy"]["default_start_policy"] == "history_baseline_to_today"
    assert by_key["ths_hot_stocks"]["recommended_action"] in {
        "create_or_migrate_table",
        "collect_forward",
        "increase_future_sampling_if_needed",
    }
    for item in audit["datasets"]:
        interpretation = item.get("coverage_interpretation") or {}
        assert "actionable_gap" in interpretation
        assert "category" in interpretation


def test_data_coverage_classification_handles_sparse_and_processing_time_datasets() -> None:
    policies = {policy.key: policy for policy in DATASET_POLICIES}
    baseline = {"start_date": "2023-05-26", "latest_date": "2026-06-12"}

    dragon_status, dragon_action, dragon_warnings = _classify(
        policies["dragon_tiger_details"],
        {
            "table_exists": True,
            "rows": 100,
            "earliest": "2026-06-02",
            "latest": "2026-06-12",
        },
        baseline,
    )
    assert dragon_status == "event_sparse"
    assert dragon_action == "monitor_or_evening_incremental"
    assert "do not compare earliest row to daily quote baseline" in dragon_warnings[0]

    announcement_status, announcement_action, announcement_warnings = _classify(
        policies["announcement_insights"],
        {
            "table_exists": True,
            "rows": 100,
            "earliest": "2026-06-05",
            "latest": "2026-06-13",
        },
        baseline,
    )
    assert announcement_status == "ready"
    assert announcement_action == "monitor"
    assert "parsed_at is processing time" in announcement_warnings[0]


@pytest.mark.slow
def test_data_backfill_plan_is_read_only_and_marks_action_readiness() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    plan = build_data_backfill_plan(max_symbols=123)

    assert plan["history_baseline"]["source_table"] == "ts_daily_quotes"
    assert plan["max_symbols"] == 123
    assert "actions" in plan
    assert "This endpoint only generates an execution plan" in plan["notes"][0]

    for action in plan["actions"]:
        assert action["sequence"] > 0
        assert action["action_id"]
        assert action["dataset_keys"]
        assert action["readiness"] in {"ready_to_queue", "requires_task_handler"}
        assert action["task_type"]
        assert isinstance(action["payload"], dict)
        assert action["idempotency_key"].startswith("data-sched:")

    if plan["actions"]:
        assert sum(plan["action_counts"].values()) == len(plan["actions"])

    actions = {item["action_id"]: item for item in plan["actions"]}
    if "adj_factor_full_universe_backfill" in actions:
        assert actions["adj_factor_full_universe_backfill"]["readiness"] == "ready_to_queue"
        assert actions["adj_factor_full_universe_backfill"]["task_type"] == "market.adj_factor_backfill"
    if "factor_history_backfill" in actions:
        assert actions["factor_history_backfill"]["readiness"] == "ready_to_queue"
        assert actions["factor_history_backfill"]["task_type"] == "factor.history_backfill"
        assert actions["factor_history_backfill"]["payload"]["chunk_days"] == 120
    if "news_provider_history_backfill" in actions:
        assert actions["news_provider_history_backfill"]["readiness"] == "ready_to_queue"
        assert actions["news_provider_history_backfill"]["task_type"] == "news.provider_backfill"
        assert actions["news_provider_history_backfill"]["payload"]["sources"] == ["cninfo", "gdelt"]


def test_data_sched_backfill_task_handlers_are_registered() -> None:
    task_types = set(known_task_types())

    assert "market.adj_factor_backfill" in task_types
    assert "factor.history_backfill" in task_types
    assert "factor.snapshot_backfill" in task_types
    assert "news.provider_backfill" in task_types
    assert "data.historical_backfill_once" in task_types
    assert "data.catchup_once" in task_types


@pytest.mark.slow
def test_data_catchup_plan_uses_dynamic_boundaries() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    plan = build_data_catchup_plan(max_market_days_back=17, max_symbols=5, include_fundamentals=False)

    assert plan["kind"] == "data_catchup_plan"
    assert plan["max_market_days_back"] == 17
    assert plan["idempotency_key"].startswith("data-catchup:once:")
    assert "fixed scheduler constant" in plan["notes"][0]
    for action in plan["actions"]:
        assert action["readiness"] == "ready_to_queue"
        assert action["idempotency_key"].startswith("data-catchup:")
        assert isinstance(action["payload"], dict)
    market = [action for action in plan["actions"] if action["action_id"] == "market_incremental_catchup"]
    if market:
        payload = market[0]["payload"]
        assert 1 <= payload["days_back"] <= 17
        assert payload["end_date"] == plan["target_trade_date"]


def test_postmarket_enrichment_decision_catches_adj_and_fund_flow_lag(monkeypatch) -> None:
    def fake_latest_dataset_dates(datasets):
        values = {
            "daily": date(2026, 6, 11),
            "daily_basic": date(2026, 6, 11),
            "adj_factors": date(2026, 6, 9),
            "stock_fund_flow_daily": date(2026, 6, 10),
        }
        return {key: values.get(key) for key in datasets}

    monkeypatch.setattr(
        "src.services.data_sync.data_incremental_schedule_service.latest_dataset_dates",
        fake_latest_dataset_dates,
    )

    decision = build_postmarket_enrichment_decision(now=datetime(2026, 6, 12, 13, 0), days_back_limit=10)

    assert decision["should_queue"] is True
    assert decision["reason"] == "local_enrichment_lag"
    assert decision["missing_datasets"] == ["adj_factors", "stock_fund_flow_daily"]
    assert decision["payload"]["datasets"] == ["adj_factors", "stock_fund_flow_daily"]
    assert decision["payload"]["end_date"] == "2026-06-11"
    assert decision["payload"]["days_back"] == 3


class _MappingRows:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _ScalarValue:
    def __init__(self, value) -> None:
        self._value = value

    def scalar_one_or_none(self):
        return self._value


def test_latest_dataset_dates_batches_known_tables_and_preserves_unknowns(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_fetch_all(statement, params):
        calls.append((str(statement), dict(params)))
        return [
            {"dataset": "daily", "latest_date": date(2026, 6, 10)},
            {"dataset": "daily_basic", "latest_date": date(2026, 6, 11)},
        ]

    monkeypatch.setattr(data_incremental_schedule_service, "fetch_all", fake_fetch_all)

    result = data_incremental_schedule_service.latest_dataset_dates(
        dataset for dataset in ("daily", "daily_basic", "unknown_dataset")
    )

    assert result == {
        "daily": date(2026, 6, 10),
        "daily_basic": date(2026, 6, 11),
        "unknown_dataset": None,
    }
    assert len(calls) == 1
    sql, params = calls[0]
    assert "UNION ALL" in sql
    assert params == {"dataset_0": "daily", "dataset_1": "daily_basic"}


def test_latest_fundamental_dates_reuses_one_session_and_keeps_table_level_fallback(monkeypatch) -> None:
    opens = 0
    calls: list[str] = []

    class FakeSession:
        def execute(self, statement, params):
            sql = str(statement)
            calls.append(sql)
            assert params == {"ts_code": "000001.SZ"}
            if "financial_indicators" in sql:
                return _ScalarValue(date(2026, 3, 31))
            if "income_statements" in sql:
                raise RuntimeError("single table failure")
            return _ScalarValue(None)

    class FakeScope:
        def __enter__(self):
            nonlocal opens
            opens += 1
            return FakeSession()

        def __exit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(fundamental_incremental_service, "session_scope", lambda: FakeScope())

    result = fundamental_incremental_service._latest_fundamental_dates("000001.sz")

    assert opens == 1
    assert len(calls) == 4
    assert result["financial_indicators"] == "2026-03-31"
    assert result["income_statements"] is None
    assert result["balance_sheets"] is None
    assert result["cashflow_statements"] is None


def test_dataset_actual_counts_batches_health_check_tables(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_fetch_all(sql, params):
        calls.append((sql, dict(params)))
        return [
            {"dataset": "daily", "trade_date": date(2026, 6, 10), "n": 5200},
            {"dataset": "daily_basic", "trade_date": date(2026, 6, 10), "n": 5198},
        ]

    monkeypatch.setattr(market_backfill_service, "pg_fetch_all", fake_fetch_all)

    result = market_backfill_service._dataset_actual_counts(
        ["daily", "daily_basic", "unknown_dataset"],
        start=date(2026, 6, 10),
        end=date(2026, 6, 11),
    )

    assert result == {
        ("daily", date(2026, 6, 10)): 5200,
        ("daily_basic", date(2026, 6, 10)): 5198,
    }
    assert len(calls) == 1
    sql, params = calls[0]
    assert "UNION ALL" in sql
    assert params == {
        "start": date(2026, 6, 10),
        "end": date(2026, 6, 11),
        "dataset_0": "daily",
        "dataset_1": "daily_basic",
    }
