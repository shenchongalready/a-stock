from __future__ import annotations

import copy
from datetime import date, datetime, timezone
import inspect
from typing import Any

import pytest

from src.services.data_sync import coverage_read_service as coverage
from src.services.data_sync import data_sync_strategy_service as strategy
from src.services.data_sync import timescale_migration_audit_service as migration_audit
from src.services.data_sync import timescale_reconciliation_service as reconciliation
from src.services.factor import factor_history_summary_service as factor_history
from src.services.market import market_signal_coverage_service as signal_quality
from src.services.news import news_governance_audit_service as governance
from src.services.news import news_search_service as news_search
from src.services.task_handler_parts import data_plans


pytestmark = pytest.mark.unit


def _facts() -> dict[str, Any]:
    datasets = []
    tables = {
        "ts_daily_quotes": "daily_quotes",
        "ts_daily_basic": "daily_basic",
        "ts_adj_factors": "adj_factors",
        "ts_stock_fund_flows": "stock_fund_flow_daily",
        "ts_stock_fund_flow_minutes": "stock_fund_flow_minutes",
        "ts_ths_hot_stocks": "ths_hot_stocks",
        "ts_dragon_tiger_details": "dragon_tiger_details",
        "ts_factor_snapshots": "factor_snapshots",
        "ts_event_returns": "event_returns",
        "ts_backtest_runs": "backtest_runs",
        "ts_backtest_equity_points": "backtest_equity_points",
        "news_articles": "news_articles",
    }
    for table, key in tables.items():
        datasets.append(
            {
                "policy": {"table": table, "key": key},
                "coverage": {
                    "table_exists": True,
                    "rows": 10,
                    "entities": 2,
                    "earliest": "2026-07-01",
                    "latest": "2026-07-20",
                },
                "status": "ready",
                "recommended_action": "monitor",
            }
        )
    return {
        "available": True,
        "snapshot": {
            "history_baseline": {
                "start_date": "2026-07-01",
                "latest_date": "2026-07-20",
                "quote_entities": 2,
            },
            "datasets": datasets,
            "policy_count": len(datasets),
            "status_counts": {"ready": len(datasets)},
            "action_counts": {"monitor": len(datasets)},
        },
        "states": {
            name: {"status": "READY"}
            for name in ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")
        },
        "summaries": {
            name: {
                "count": 10,
                "distinct_entities": 2,
                "earliest": "2026-07-01",
                "latest": "2026-07-20",
                "updated_at": "2026-07-21T00:00:00+00:00",
            }
            for name in ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")
        },
    }


def test_coverage_facts_are_one_bounded_small_table_query(monkeypatch) -> None:
    sql_seen: list[str] = []

    def fake_fetch(sql: str):
        sql_seen.append(sql)
        facts = _facts()
        return {
            "snapshot": facts["snapshot"],
            "states": facts["states"],
            "summaries": facts["summaries"],
            "generated_at": datetime(2026, 7, 21, tzinfo=timezone.utc),
            "source_latest_date": date(2026, 7, 20),
        }

    monkeypatch.setattr(coverage, "fetch_one", fake_fetch)
    result = coverage.read_materialized_coverage_facts()
    assert result["available"] is True
    assert len(sql_seen) == 1
    assert "data_coverage_snapshots" in sql_seen[0]
    assert "data_coverage_summary_state" in sql_seen[0]
    assert "data_coverage_summary" in sql_seen[0]
    assert "ts_daily_quotes" not in sql_seen[0]


def test_reconciliation_reuses_one_materialized_fact_read(monkeypatch) -> None:
    calls = {"facts": 0}
    monkeypatch.setattr(
        reconciliation,
        "read_materialized_coverage_facts",
        lambda: calls.__setitem__("facts", calls["facts"] + 1) or _facts(),
    )
    monkeypatch.setattr(reconciliation, "_policy_summary", lambda: [])
    monkeypatch.setattr(reconciliation, "_continuous_aggregate_summary", lambda: [])
    out = reconciliation.run_timescale_reconciliation(persist=True)
    assert calls["facts"] == 1
    assert out["persisted"] is False
    assert out["mode"] == "exact"
    assert out["evidence_mode"] == "materialized_coverage"
    assert out["summary"]["count_mode"] == "materialized_coverage"
    assert out["summary"]["target_rows"] == 110
    assert all(item["details"]["target"]["count_mode"].startswith("coverage_") for item in out["checks"])


def test_backfill_plan_reads_snapshot_and_never_live_audit(monkeypatch) -> None:
    monkeypatch.setattr(strategy, "read_materialized_coverage_facts", _facts)
    monkeypatch.setattr(
        strategy,
        "build_data_sync_strategy_audit",
        lambda: pytest.fail("GET attempted a live coverage audit"),
    )
    out = strategy.build_data_backfill_plan()
    assert out["status"] == "no_action_needed"
    assert out["history_baseline"]["start_date"] == "2026-07-01"


def test_backfill_execution_mode_uses_latest_live_facts_not_snapshot(monkeypatch) -> None:
    stale = _facts()
    live = copy.deepcopy(stale["snapshot"])
    live_adj = next(item for item in live["datasets"] if item["policy"]["key"] == "adj_factors")
    live_adj["status"] = "history_gap"
    live_adj["recommended_action"] = "backfill_history_from_baseline"
    live_signal = next(
        item for item in live["datasets"] if item["policy"]["key"] == "stock_fund_flow_daily"
    )
    live_signal["status"] = "history_gap"
    live_signal["recommended_action"] = "backfill_history_from_baseline"
    calls = {"snapshot": 0, "live": 0}
    monkeypatch.setattr(
        strategy,
        "read_materialized_coverage_facts",
        lambda: calls.__setitem__("snapshot", calls["snapshot"] + 1) or stale,
    )
    monkeypatch.setattr(
        strategy,
        "build_data_sync_strategy_audit",
        lambda: calls.__setitem__("live", calls["live"] + 1) or live,
    )

    get_plan = strategy.build_data_backfill_plan()
    execution_plan = strategy.build_data_backfill_plan(evidence_mode="execution_live")

    assert not any(action["task_type"] == "market.adj_factor_backfill" for action in get_plan["actions"])
    assert any(action["task_type"] == "market.adj_factor_backfill" for action in execution_plan["actions"])
    signal_action = next(
        action for action in execution_plan["actions"] if action["task_type"] == "market.signal_backfill"
    )
    assert signal_action["payload"]["dry_run"] is False
    assert calls == {"snapshot": 1, "live": 1}


def test_backfill_unavailable_get_is_blocked_but_worker_fails_loud(monkeypatch) -> None:
    monkeypatch.setattr(
        strategy,
        "read_materialized_coverage_facts",
        lambda: {"available": False, "reason": "snapshot missing"},
    )
    assert strategy.build_data_backfill_plan()["status"] == "blocked"

    monkeypatch.setattr(data_plans, "update_task_progress", lambda *_a, **_k: None)
    monkeypatch.setattr(
        data_plans,
        "build_data_backfill_plan",
        lambda **_k: {"status": "blocked", "reason": "live facts failed"},
    )
    with pytest.raises(RuntimeError, match="live facts failed"):
        data_plans._data_historical_backfill_once_task(9, {})


def test_backfill_worker_explicitly_selects_execution_live(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_plan(**kwargs):
        captured.update(kwargs)
        return {"status": "no_action_needed", "actions": [], "history_baseline": {}}

    monkeypatch.setattr(data_plans, "build_data_backfill_plan", fake_plan)
    monkeypatch.setattr(data_plans, "update_task_progress", lambda *_a, **_k: None)
    result = data_plans._data_historical_backfill_once_task(10, {})

    assert captured["evidence_mode"] == "execution_live"
    assert result["action_count"] == 0


def test_factor_history_flags_are_readonly_compatibility(monkeypatch) -> None:
    calls = {"batch": 0}
    monkeypatch.setattr(factor_history, "_latest_factor_date", lambda *_a, **_k: date(2026, 7, 20))
    monkeypatch.setattr(
        factor_history,
        "_current_factor_rows",
        lambda *_a, **_k: [
            {"factor_name": "valuation", "factor_date": date(2026, 7, 20), "factor_value": 0.0, "metadata": {}}
        ],
    )
    monkeypatch.setattr(factor_history, "_market_percentiles", lambda **_k: {})
    monkeypatch.setattr(factor_history, "_own_history_stats", lambda **_k: {})
    monkeypatch.setattr(
        factor_history,
        "_prefetch_effectiveness_rows",
        lambda **_k: calls.__setitem__("batch", calls["batch"] + 1) or {},
    )
    out = factor_history.get_factor_history_summary(
        ts_code="000001.SZ",
        factors=["valuation"],
        windows=(365,),
        force_refresh=True,
        compute_effectiveness_on_miss=True,
    )
    assert calls["batch"] == 1
    assert out["factors"][0]["effectiveness"]["365d"]["cache_hit"] is False
    assert "_compute_effectiveness_daily_stats" not in inspect.getsource(factor_history)


def _news_row(news_id: int, score: float) -> dict[str, Any]:
    moment = datetime(2026, 7, 20, tzinfo=timezone.utc)
    return {
        "id": news_id,
        "legacy_news_id": None,
        "title": f"n-{news_id}",
        "summary": None,
        "content": "body",
        "source": "unit",
        "url": None,
        "published_at": moment,
        "news_type": "other",
        "language": "zh",
        "country": "CN",
        "sentiment": None,
        "impact_level": None,
        "credibility_score": 0.5,
        "source_type": "media",
        "source_confidence": 0.5,
        "source_status": "ACTIVE",
        "revision": 1,
        "created_at": moment,
        "updated_at": moment,
        "matched_ts_codes": [],
        "is_read": False,
        "bookmarked": False,
        "hidden": False,
        "user_note": None,
        "evidence_refs": [],
        "_effective_event_time": moment,
        "max_link_confidence": 0.0,
        "text_rank": 0.0,
        "title_similarity": 0.0,
        "summary_similarity": 0.0,
        "title_hit": 0,
        "summary_hit": 0,
        "search_score": score,
        "ranking_score": score,
    }


def test_news_search_is_bounded_select_then_single_hydrate(monkeypatch) -> None:
    rows = [_news_row(3, 3.0), _news_row(2, 2.0), _news_row(1, 1.0)]
    calls: list[str] = []

    def fake_fetch(sql: str, params: dict[str, Any]):
        calls.append(sql)
        if "a.id = ANY(:page_ids)" in sql:
            return [row for row in rows if row["id"] in params["page_ids"]]
        return rows

    monkeypatch.setattr(news_search, "fetch_all", fake_fetch)
    result = news_search.search_news_articles(query="unit", limit=2)
    assert len(calls) == 2
    assert "a.content" not in calls[0]
    assert "a.id = ANY(:page_ids)" in calls[1]
    assert [item["postgres_news_id"] for item in result["items"]] == [3, 2]
    assert result["has_more"] is True


def test_news_hydration_groups_refs_without_json_type_drift() -> None:
    created_at = datetime(2026, 7, 20, 8, 30, tzinfo=timezone.utc)
    base = _news_row(7, 1.0)
    base.pop("evidence_refs")
    first = {
        **base,
        "_ref_id": 12,
        "_ref_news_id": 7,
        "_ref_created_at": created_at,
        "_ref_updated_at": created_at,
    }
    second = {
        **base,
        "_ref_id": 11,
        "_ref_news_id": 7,
        "_ref_created_at": created_at,
        "_ref_updated_at": created_at,
    }

    grouped = news_search._group_hydrated_news_rows([first, second])

    assert list(grouped) == [7]
    assert [ref["id"] for ref in grouped[7]["evidence_refs"]] == [12, 11]
    assert grouped[7]["evidence_refs"][0]["created_at"] is created_at
    assert not any(key.startswith("_ref_") for key in grouped[7])


def test_governance_uses_registry_estimates_without_count_or_files(monkeypatch) -> None:
    monkeypatch.setattr(governance, "read_materialized_coverage_facts", _facts)
    sql_seen: list[str] = []

    def fake_fetch(sql: str, params: dict[str, Any] | None = None):
        sql_seen.append(sql)
        if "pg_class" in sql:
            return [
                {"table_name": table, "table_exists": True, "estimated_rows": 1}
                for table in sorted(governance.AUDIT_TABLES)
            ]
        if "news_ingest_batches" in sql:
            return []
        raise AssertionError(sql)

    monkeypatch.setattr(governance, "fetch_all", fake_fetch)
    out = governance.build_news_governance_audit(include_timescale=False)
    assert out["duckdb_retirement"]["status"] == "unavailable"
    assert not any("COUNT(" in sql.upper() for sql in sql_seen)
    assert "PROJECT_ROOT" not in inspect.getsource(governance)


def test_signal_quality_uses_materialized_snapshot_only(monkeypatch) -> None:
    monkeypatch.setattr(signal_quality, "read_materialized_coverage_facts", _facts)
    monkeypatch.setattr(signal_quality, "_daily_fund_flow_quality", lambda **_k: pytest.fail("live scan"))
    out = signal_quality.build_market_signal_quality_report()
    assert out["status"] == "ready_with_known_limits"
    assert out["datasets"]["stock_fund_flow_daily"]["summary"]["count"] == 10
    assert out["datasets"]["stock_fund_flow_daily"]["missing_points"] is None


def test_diff_batches_all_bounded_samples_in_one_sql(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        migration_audit,
        "fetch_all",
        lambda sql, params: calls.append(sql)
        or [{"target_table": "ts_daily_quotes", "sample_row": {"ts_code": "000001.SZ"}}],
    )
    injected = {
        "checks": [
            {
                "target_table": "ts_daily_quotes",
                "status": "ok",
                "target_count": 1,
                "details": {
                    "target": {
                        "latest": "2026-07-20",
                        "count_mode": "coverage_summary_ready",
                    }
                },
            },
            {"target_table": "ts_daily_basic", "status": "unavailable", "target_count": None},
        ]
    }
    out = migration_audit.run_timescale_diff_report(reconciliation=injected, sample_size=3)
    assert len(calls) == 1
    assert calls[0].count("LIMIT :limit") == 1
    assert "trade_date >= DATE '2026-07-01'" in calls[0]
    assert "trade_date < DATE '2026-08-01'" in calls[0]
    assert calls[0].index("trade_date >=") < calls[0].index("ORDER BY") < calls[0].index("LIMIT")
    assert out["reports"][0]["sampled_target_rows"] == 1
    assert out["reports"][1]["sampled_target_rows"] == 0


def test_diff_missing_or_untrusted_latest_never_falls_back_to_unbounded_sql(monkeypatch) -> None:
    monkeypatch.setattr(
        migration_audit,
        "fetch_all",
        lambda *_a, **_k: pytest.fail("untrusted coverage reached a fact table"),
    )
    injected = {
        "checks": [
            {
                "target_table": "ts_daily_quotes",
                "status": "ok",
                "target_count": 1,
                "details": {"target": {"latest": None, "count_mode": "coverage_summary_ready"}},
            },
            {
                "target_table": "ts_daily_basic",
                "status": "ok",
                "target_count": 1,
                "details": {
                    "target": {
                        "latest": "2026-07-20",
                        "count_mode": "coverage_snapshot",
                        "snapshot_status": "stale",
                    }
                },
            },
        ]
    }

    out = migration_audit.run_timescale_diff_report(reconciliation=injected, sample_size=3)

    assert [report["sampled_target_rows"] for report in out["reports"]] == [0, 0]
