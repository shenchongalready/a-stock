from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import pytest

from src.workflows import premarket_workflow, stock_analysis_workflow
from src.services import alert_rule_service
from src.services.data_sync import task_run_service
from src.schedulers import jobs as scheduler_jobs


def test_hd1_stock_analysis_reuses_existing_report_before_nodes(monkeypatch):
    called = {"node": False}

    def existing_report(**kwargs):
        assert kwargs["report_type"] == "stock_analysis"
        assert kwargs["subject_ts_code"] == "000001.SZ"
        assert kwargs["user_id"] == 7
        return {"id": 1001, "report_document_id": 42, "report_type": "stock_analysis"}

    def should_not_run(state):
        called["node"] = True
        return state

    monkeypatch.setattr(stock_analysis_workflow, "find_existing_report_by_business_key", existing_report)
    monkeypatch.setattr(stock_analysis_workflow, "STOCK_NODES", [("ShouldNotRun", should_not_run)])

    result = stock_analysis_workflow.run_stock_analysis_workflow(ts_code="000001.SZ", user_id=7)

    assert called["node"] is False
    assert result["report_id"] == 42
    assert result["legacy_report_id"] == 1001
    assert result["trace"] == [{"node": "IdempotencyGate", "ok": True}]


def test_hd1_premarket_reuses_existing_report_before_nodes(monkeypatch):
    called = {"node": False}

    def existing_report(**kwargs):
        assert kwargs["report_type"] == "premarket"
        assert kwargs["subject_ts_code"] is None
        assert kwargs["trade_date"] == "2026-06-17"
        assert kwargs["account_id"] == 9
        return {"id": 2002, "report_document_id": 77, "report_type": "premarket"}

    def should_not_run(state):
        called["node"] = True
        return state

    monkeypatch.setattr(premarket_workflow, "find_existing_report_by_business_key", existing_report)
    monkeypatch.setattr(premarket_workflow, "PREMARKET_NODES", [("ShouldNotRun", should_not_run)])

    result = premarket_workflow.run_premarket_workflow(
        user_id=7,
        account_id=9,
        trade_date="2026-06-17",
    )

    assert called["node"] is False
    assert result["report"]["report_document_id"] == 77
    assert result["notifications"] == []
    assert result["trace"] == [{"node": "IdempotencyGate", "ok": True}]


def test_hd2_action_queue_conflict_reuses_existing_action(monkeypatch):
    captured = {"insert_sql": "", "select_params": None}

    def fake_fetch_one_returning(sql, params):
        captured["insert_sql"] = sql
        assert params["source_id"] == 123
        return None

    def fake_fetch_one(sql, params):
        captured["select_params"] = params
        assert "source_type = 'ALERT'" in sql
        return {"id": 456, "source_type": "ALERT", "source_id": 123, "rule_type": "PRICE_REACH_BUY"}

    monkeypatch.setattr(alert_rule_service, "fetch_one_returning", fake_fetch_one_returning)
    monkeypatch.setattr(alert_rule_service, "fetch_one", fake_fetch_one)

    action = alert_rule_service._create_action_queue_for_trigger(
        {
            "family_id": 1,
            "user_id": 7,
            "account_id": 9,
            "portfolio_id": None,
            "ts_code": "000001.SZ",
            "stock_name": "Ping An",
            "rule_type": "PRICE_REACH_BUY",
        },
        {"id": 123},
        {"price": "10.00"},
    )

    assert "ON CONFLICT (source_type, source_id) DO NOTHING" in captured["insert_sql"]
    assert captured["select_params"] == {"source_id": 123}
    assert action["id"] == 456


def test_hd3_alert_trigger_chain_persists_in_one_transaction(monkeypatch):
    executed: list[str] = []

    class FakeResult:
        def __init__(self, row=None):
            self.row = row or {}

        def mappings(self):
            return self

        def one(self):
            return self.row

        def one_or_none(self):
            return self.row

    class FakeSession:
        def execute(self, sql, params=None):
            sql_text = str(sql)
            executed.append(sql_text)
            if "INSERT INTO alert_triggers" in sql_text:
                return FakeResult({"id": 123, "rule_id": params["rule_id"], "ts_code": params["ts_code"]})
            if "INSERT INTO action_queue" in sql_text:
                return FakeResult({"id": 456, "source_type": "ALERT", "source_id": params["source_id"]})
            return FakeResult({})

    @contextmanager
    def fake_session_scope():
        yield FakeSession()

    monkeypatch.setattr(alert_rule_service, "session_scope", fake_session_scope)

    trigger, action = alert_rule_service._persist_alert_trigger_transaction(
        {"id": 9, "ts_code": "000001.SZ", "rule_type": "PRICE_REACH_BUY"},
        price=Decimal("10"),
        distance=Decimal("0"),
        snapshot={"price": "10"},
    )

    joined = "\n".join(executed)
    assert trigger["id"] == 123
    assert action["id"] == 456
    assert "INSERT INTO alert_triggers" in joined
    assert "INSERT INTO action_queue" in joined
    assert "UPDATE alert_triggers" in joined
    assert "last_triggered_at = now()" in joined


def test_hd3_notify_not_called_when_trigger_transaction_fails(monkeypatch):
    monkeypatch.setattr(
        alert_rule_service,
        "execute",
        lambda sql, *_args, **_kwargs: 0 if "WITH candidates AS MATERIALIZED" in sql else 1,
    )
    monkeypatch.setattr(alert_rule_service, "_latest_price", lambda _ts_code: {"price": "9.50"})
    monkeypatch.setattr(
        alert_rule_service,
        "_persist_alert_trigger_transaction",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("db failed")),
    )
    monkeypatch.setattr(
        alert_rule_service,
        "notify",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("notify must stay outside failed transaction")),
    )

    with pytest.raises(RuntimeError, match="db failed"):
        alert_rule_service.evaluate_alert_rule(
            {
                "id": 9,
                "user_id": 7,
                "ts_code": "000001.SZ",
                "rule_type": "PRICE_REACH_BUY",
                "comparator": "LTE",
                "threshold_value": 10,
                "status": "ACTIVE",
                "notify_channels": "local_log",
            }
        )


def test_hd4_stock_analysis_non_save_node_failure_degrades_to_missing(monkeypatch):
    monkeypatch.setattr(stock_analysis_workflow, "find_existing_report_by_business_key", lambda **_kwargs: None)

    def failing_node(state):
        raise RuntimeError("provider timeout")

    def save_node(state):
        assert state["missing"] == [{"node": "LoadFinancialDataNode", "reason": "provider timeout"}]
        state["report"] = {
            "id": 9001,
            "report_document_id": 901,
            "missing_sections": ["LoadFinancialDataNode"],
        }
        return state

    monkeypatch.setattr(
        stock_analysis_workflow,
        "STOCK_NODES",
        [("LoadFinancialDataNode", failing_node), ("SaveAnalysisNode", save_node)],
    )

    result = stock_analysis_workflow.run_stock_analysis_workflow(ts_code="000001.SZ", user_id=7)

    assert result["report_id"] == 901
    assert result["trace"][0] == {"node": "LoadFinancialDataNode", "ok": False, "error": "provider timeout"}
    assert result["trace"][1] == {"node": "SaveAnalysisNode", "ok": True}


def test_hd4_stock_analysis_save_failure_still_fails(monkeypatch):
    monkeypatch.setattr(stock_analysis_workflow, "find_existing_report_by_business_key", lambda **_kwargs: None)
    monkeypatch.setattr(
        stock_analysis_workflow,
        "STOCK_NODES",
        [("SaveAnalysisNode", lambda _state: (_ for _ in ()).throw(RuntimeError("write failed")))],
    )

    with pytest.raises(RuntimeError, match="write failed"):
        stock_analysis_workflow.run_stock_analysis_workflow(ts_code="000001.SZ", user_id=7)


def test_hd5_reclaim_stale_task_runs_reads_deadline_and_heartbeat(monkeypatch):
    calls: list[str] = []

    def fake_fetch_all(sql, params):
        calls.append(sql)
        assert params["heartbeat_stale_minutes"] == 30
        assert params["limit"] == 100
        return [
            {"id": 1, "status": "queued"},
            {"id": 2, "status": "failed", "payload": {}},
            {"id": 3, "status": "failed", "payload": {}},
        ]

    monkeypatch.setattr(task_run_service, "fetch_all", fake_fetch_all)

    result = task_run_service.reclaim_stale_task_runs()

    joined = "\n".join(calls)
    assert result == {"requeued": 1, "failed": 2}
    assert "deadline_at IS NOT NULL AND deadline_at < now()" in joined
    assert "last_heartbeat_at IS NOT NULL" in joined
    assert "lease_expires_at < now()" in joined
    assert "TASK_LEASE_EXPIRED_REQUEUED" in joined
    assert "TASK_LEASE_EXPIRED_FAILED" in joined
    assert "FOR UPDATE SKIP LOCKED" in joined


def test_hd6_reclaim_stale_queued_task_runs_uses_scheduled_at(monkeypatch):
    captured = {"sql": "", "params": None}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return [{"id": 11, "status": "queued"}]

    monkeypatch.setattr(task_run_service, "fetch_all", fake_fetch_all)

    rows = task_run_service.reclaim_stale_queued_task_runs(stale_minutes=7, limit=9)

    assert rows == [{"id": 11, "status": "queued"}]
    assert captured["params"] == {"stale_minutes": 7, "limit": 9}
    assert "status = 'queued'" in captured["sql"]
    assert "scheduled_at < now() - (:stale_minutes * INTERVAL '1 minute')" in captured["sql"]
    assert "STALE_QUEUED_REDISPATCH" in captured["sql"]


def test_hd6_scheduler_dispatch_failure_is_recorded(monkeypatch):
    failed = {}
    monkeypatch.setattr(
        scheduler_jobs,
        "create_task_run",
        lambda **_kwargs: {"id": 55, "status": "queued"},
    )
    monkeypatch.setattr(
        scheduler_jobs,
        "enqueue_task_run",
        lambda _task_id: (_ for _ in ()).throw(RuntimeError("redis unavailable")),
    )

    def fake_mark_failed(task_id, *, error_code, error_summary, result=None):
        failed.update({"task_id": task_id, "error_code": error_code, "error_summary": error_summary})
        return {"id": task_id, "status": "failed"}

    monkeypatch.setattr(scheduler_jobs, "mark_task_failed", fake_mark_failed)

    result = scheduler_jobs._enqueue_scheduler_task(
        task_type="alert.evaluation",
        payload={},
        idempotency_key="pytest-dispatch-fail",
    )

    assert result["queued"] is False
    assert result["error"] == "redis unavailable"
    assert failed == {"task_id": 55, "error_code": "DISPATCH_FAILED", "error_summary": "redis unavailable"}


def test_hd6_task_queue_reaper_redispatches_and_marks_failures(monkeypatch):
    failures = []
    monkeypatch.setattr(
        scheduler_jobs,
        "reclaim_expired_task_runs",
        lambda **kwargs: {"requeued": [], "failed": []},
    )
    monkeypatch.setattr(
        scheduler_jobs,
        "reclaim_stale_queued_task_runs",
        lambda **kwargs: [{"id": 1}, {"id": 2}],
    )

    def fake_enqueue(task_id):
        if task_id == 2:
            raise RuntimeError("broker down")
        return {"task_id": task_id, "message_id": "m1", "queue_name": "default"}

    monkeypatch.setattr(scheduler_jobs, "enqueue_task_run", fake_enqueue)
    monkeypatch.setattr(
        scheduler_jobs,
        "mark_task_failed",
        lambda task_id, **kwargs: failures.append({"task_id": task_id, **kwargs}),
    )

    result = scheduler_jobs.job_task_queue_reaper({"stale_minutes": 5, "limit": 10})

    assert result["scanned"] == 2
    assert result["dispatched"] == 1
    assert result["failed"] == 1
    assert failures[0]["task_id"] == 2
    assert failures[0]["error_code"] == "DISPATCH_FAILED"


def test_hd7_mark_task_running_claims_only_queued(monkeypatch):
    captured = {"sql": ""}

    def fake_fetch_one_returning(sql, params):
        captured["sql"] = sql
        assert params["task_id"] == 99
        return None

    monkeypatch.setattr(task_run_service, "fetch_one_returning", fake_fetch_one_returning)

    assert task_run_service.mark_task_running(99) is None
    assert "WHERE id = :task_id AND status = 'queued'" in captured["sql"]
    assert "status IN ('queued', 'running')" not in captured["sql"]


def test_hd8_news_url_hash_ddl_matches_upsert_predicate():
    schema_source = Path("src/infrastructure/schema.py").read_text(encoding="utf-8")
    migration_source = Path("alembic/versions/20260617_048_news_url_hash_partial_index.py").read_text(encoding="utf-8")
    store_source = Path("src/services/news/store.py").read_text(encoding="utf-8")

    assert "UNIQUE(url_hash)" not in schema_source
    assert "CREATE UNIQUE INDEX IF NOT EXISTS uq_news_articles_url_hash" in schema_source
    assert "WHERE url_hash IS NOT NULL" in schema_source
    assert "ALTER TABLE IF EXISTS news_articles DROP CONSTRAINT IF EXISTS news_articles_url_hash_key" in migration_source
    assert "DROP INDEX IF EXISTS uq_news_articles_url_hash" in migration_source
    assert "ON CONFLICT (url_hash) WHERE url_hash IS NOT NULL DO UPDATE SET" in store_source
