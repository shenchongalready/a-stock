from __future__ import annotations

import asyncio
import json
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from src.infrastructure import postgres
from src.infrastructure.exceptions import task_concurrency_conflict_handler
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.infrastructure.task_execution_context import task_statement_timeout
from src.services.data_sync import task_run_creation_service, task_run_service
from src.services.data_sync.task_concurrency_service import (
    TASK_FLIGHT_PAYLOAD_KEY,
    TaskFlight,
    canonical_task_fingerprint,
)
from src.services.data_sync.task_execution_policy import (
    QUEUE_STATEMENT_TIMEOUT_MS,
    TASK_EXECUTION_POLICY,
    TASK_QUEUE_NAMES,
    ConcurrencyKeyContext,
    get_task_execution_policy,
)
from src.services.data_sync.task_handlers import known_task_types


pytestmark = pytest.mark.unit


def test_all_56_registered_task_types_have_queue_and_timeout_policy() -> None:
    assert len(known_task_types()) == 56
    assert set(TASK_EXECUTION_POLICY) == set(known_task_types())
    assert Counter(policy.queue_name for policy in TASK_EXECUTION_POLICY.values()) == {
        "interactive": 8,
        "alert": 2,
        "ingest": 7,
        "llm": 4,
        "backfill": 33,
        "default": 2,
    }
    assert QUEUE_STATEMENT_TIMEOUT_MS == {
        "alert": 10_000,
        "interactive": 30_000,
        "llm": 30_000,
        "ingest": 120_000,
        "backfill": 300_000,
        "default": 30_000,
    }
    assert all(
        policy.statement_timeout_ms == QUEUE_STATEMENT_TIMEOUT_MS[policy.queue_name]
        for policy in TASK_EXECUTION_POLICY.values()
    )


def test_unregistered_inline_task_falls_back_to_default_and_warns_once(caplog) -> None:
    task_type = "factor_science.fs_prep1_calibration"
    with caplog.at_level("WARNING"):
        first = get_task_execution_policy(task_type)
        second = get_task_execution_policy(task_type)

    assert first is second
    assert first.queue_name == "default"
    assert first.statement_timeout_ms == 30_000
    assert sum(task_type in record.message for record in caplog.records) == 1


def test_six_queue_names_select_matching_thin_actor() -> None:
    from src.workers.tasks import run_task_by_id, task_actor_for_queue

    for queue_name in TASK_QUEUE_NAMES:
        assert task_actor_for_queue(queue_name).queue_name == queue_name
    assert run_task_by_id.queue_name == "default"


def test_enqueue_reads_persisted_queue_and_sends_only_task_id(monkeypatch) -> None:
    from src.infrastructure import task_queue
    from src.services.data_sync import task_run_service as run_service
    from src.workers import tasks

    captured: dict[str, object] = {}

    class FakeMessage:
        message_id = "message-1"
        queue_name = "ingest"

    class FakeActor:
        def send(self, task_id):  # noqa: ANN001
            captured["task_id"] = task_id
            return FakeMessage()

    monkeypatch.setattr(task_queue, "configure_dramatiq_broker", lambda: None)
    monkeypatch.setattr(run_service, "get_task_run", lambda _task_id: {"id": 5, "queue_name": "ingest"})
    monkeypatch.setattr(
        tasks,
        "task_actor_for_queue",
        lambda queue_name: captured.update(queue_name=queue_name) or FakeActor(),
    )

    result = task_queue.enqueue_task_run(5)

    assert captured == {"queue_name": "ingest", "task_id": 5}
    assert result == {"task_id": 5, "message_id": "message-1", "queue_name": "ingest", "delay_ms": 0}


def test_single_stock_policy_uses_same_flight_key_but_canonical_params_differ() -> None:
    policy = TASK_EXECUTION_POLICY["report.stock_analysis"]
    common = {
        "task_type": "report.stock_analysis",
        "created_by_user_id": 7,
        "account_id": 9,
        "idempotency_key": None,
    }
    first = ConcurrencyKeyContext(payload={"ts_code": "600000.sh", "window_days": 30}, **common)
    second = ConcurrencyKeyContext(payload={"ts_code": "600000.SH", "window_days": 60}, **common)

    assert policy.concurrency_key(first) == policy.concurrency_key(second)
    assert canonical_task_fingerprint(
        task_type=first.task_type,
        payload=first.payload,
        created_by_user_id=first.created_by_user_id,
        account_id=first.account_id,
    ) != canonical_task_fingerprint(
        task_type=second.task_type,
        payload=second.payload,
        created_by_user_id=second.created_by_user_id,
        account_id=second.account_id,
    )


def test_news_and_market_flight_keys_span_scheduler_slots_and_param_variants() -> None:
    news_policy = TASK_EXECUTION_POLICY["news.incremental_sync"]
    market_policy = TASK_EXECUTION_POLICY["market.incremental_sync"]
    base = {
        "created_by_user_id": None,
        "account_id": None,
        "idempotency_key": None,
    }

    assert news_policy.concurrency_key(
        ConcurrencyKeyContext(
            task_type="news.incremental_sync",
            payload={"sources": ["cls"], "slot": "10:00"},
            **base,
        )
    ) == news_policy.concurrency_key(
        ConcurrencyKeyContext(
            task_type="news.incremental_sync",
            payload={"sources": ["gdelt"], "slot": "10:30"},
            **base,
        )
    )
    assert market_policy.concurrency_key(
        ConcurrencyKeyContext(
            task_type="market.incremental_sync",
            payload={"datasets": ["daily"]},
            **base,
        )
    ) == market_policy.concurrency_key(
        ConcurrencyKeyContext(
            task_type="market.incremental_sync",
            payload={"datasets": ["adj_factors"]},
            **base,
        )
    )


def test_create_task_run_auto_routes_and_stamps_concurrency_key(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_insert(_sql, params):  # noqa: ANN001
        captured.update(params)
        return {"id": 41, **params}

    monkeypatch.setattr(task_run_creation_service, "fetch_one_returning", fake_insert)
    monkeypatch.setattr(task_run_creation_service, "get_active_task_run_by_concurrency_key", lambda _key: None)
    monkeypatch.setattr(
        task_run_creation_service,
        "acquire_task_flight",
        lambda key, ttl_seconds: TaskFlight(True, "owner", "redis-key", key, degraded=True),
    )

    task = task_run_service.create_task_run(
        task_type="market.incremental_sync",
        payload={"datasets": ["daily_basic", "daily"]},
    )

    assert task.created is True
    assert captured["queue_name"] == "ingest"
    assert str(captured["concurrency_key"]).startswith("market.incremental_sync:")
    payload = json.loads(str(captured["payload"]))
    assert payload[TASK_FLIGHT_PAYLOAD_KEY]["canonical_fingerprint"]


def test_db_unique_race_reuses_same_request_and_different_request_is_409(monkeypatch) -> None:
    task_type = "report.stock_analysis"
    old_payload = {"ts_code": "600000.SH", "window_days": 30}
    fingerprint = canonical_task_fingerprint(
        task_type=task_type,
        payload=old_payload,
        created_by_user_id=7,
        account_id=9,
    )
    existing = {
        "id": 88,
        "task_type": task_type,
        "status": "running",
        "created_by_user_id": 7,
        "account_id": 9,
        "payload": {
            **old_payload,
            TASK_FLIGHT_PAYLOAD_KEY: {"canonical_fingerprint": fingerprint},
        },
    }
    monkeypatch.setattr(
        task_run_creation_service,
        "acquire_task_flight",
        lambda key, ttl_seconds: TaskFlight(False, "owner", "redis-key", key),
    )
    monkeypatch.setattr(task_run_creation_service, "release_task_flight", lambda _flight: None)

    calls = iter([None, existing])
    monkeypatch.setattr(task_run_creation_service, "get_active_task_run_by_concurrency_key", lambda _key: next(calls))
    monkeypatch.setattr(
        task_run_creation_service,
        "fetch_one_returning",
        lambda _sql, _params: (_ for _ in ()).throw(
            IntegrityError("INSERT task_runs", _params, RuntimeError("partial unique violation"))
        ),
    )
    reused = task_run_service.create_task_run(
        task_type=task_type,
        payload=old_payload,
        created_by_user_id=7,
        account_id=9,
    )
    assert reused.created is False
    assert reused.reuse_reason == "single_flight_active"
    assert reused["id"] == 88

    calls = iter([None, existing])
    monkeypatch.setattr(task_run_creation_service, "get_active_task_run_by_concurrency_key", lambda _key: next(calls))
    with pytest.raises(TaskConcurrencyConflict) as error:
        task_run_service.create_task_run(
            task_type=task_type,
            payload={"ts_code": "600000.SH", "window_days": 60},
            created_by_user_id=7,
            account_id=9,
        )
    assert error.value.existing_task_id == 88

    response = asyncio.run(task_concurrency_conflict_handler(None, error.value))  # type: ignore[arg-type]
    assert response.status_code == 409
    assert json.loads(response.body) == {
        "detail": "task already running with different parameters: report.stock_analysis existing_task_id=88"
    }


def test_active_idempotency_hit_still_rejects_different_canonical_params(monkeypatch) -> None:
    task_type = "report.stock_analysis"
    existing = {
        "id": 89,
        "task_type": task_type,
        "status": "queued",
        "created_by_user_id": 7,
        "account_id": None,
        "payload": {"ts_code": "600000.SH", "model": "model-a"},
    }
    monkeypatch.setattr(task_run_creation_service, "get_task_run_by_idempotency_key", lambda _key: existing)

    with pytest.raises(TaskConcurrencyConflict):
        task_run_service.create_task_run(
            task_type=task_type,
            payload={"ts_code": "600000.SH", "model": "model-b"},
            idempotency_key="client-key",
            created_by_user_id=7,
        )


def test_scheduler_skips_dispatch_when_single_flight_reuses_active_task(monkeypatch) -> None:
    from src.schedulers import jobs

    existing = task_run_service.TaskRunRecord(
        {"id": 99, "status": "running"},
        created=False,
        reuse_reason="single_flight_active",
    )
    monkeypatch.setattr(jobs, "create_task_run", lambda **_kwargs: existing)
    monkeypatch.setattr(
        jobs,
        "enqueue_task_run",
        lambda _task_id: (_ for _ in ()).throw(AssertionError("reused task must not dispatch")),
    )

    result = jobs._enqueue_scheduler_task(
        task_type="news.event_ingest",
        payload={},
        idempotency_key="scheduler:test",
    )

    assert result["queued"] is False
    assert result["skipped"] is True
    assert result["existing_task_id"] == 99


def test_session_scope_injects_task_statement_timeout_before_repository_queries(monkeypatch) -> None:
    class FakeSession:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, str] | None]] = []
            self.committed = False
            self.closed = False

        def execute(self, sql, params=None):  # noqa: ANN001
            self.calls.append((str(sql), params))

        def commit(self) -> None:
            self.committed = True

        def rollback(self) -> None:
            raise AssertionError("unexpected rollback")

        def close(self) -> None:
            self.closed = True

    session = FakeSession()
    monkeypatch.setattr(postgres, "get_session_factory", lambda: lambda: session)
    monkeypatch.setattr(postgres, "_text", lambda value: value)

    with task_statement_timeout(120_000):
        with postgres.session_scope() as active:
            active.execute("SELECT repository_query")

    assert session.calls[0] == (
        "SELECT set_config('statement_timeout', :statement_timeout_ms, true)",
        {"statement_timeout_ms": "120000"},
    )
    assert session.calls[1][0] == "SELECT repository_query"
    assert session.committed is True
    assert session.closed is True


def test_migration_has_partial_unique_active_index_and_analyze() -> None:
    source = Path("alembic/versions/20260716_102_task_run_concurrency_key.py").read_text(encoding="utf-8")

    assert 'down_revision: str | None = "20260716_101"' in source
    assert 'sa.Column("concurrency_key", sa.Text(), nullable=True)' in source
    assert 'unique=True' in source
    assert "status IN ('queued', 'running')" in source
    assert 'op.execute("ANALYZE task_runs")' in source


def test_worker_liveness_reports_each_missing_split_queue(monkeypatch) -> None:
    from src.services.data_sync import worker_health_service

    class FakeRedis:
        def scan_iter(self, _pattern):  # noqa: ANN001
            return ["a_stock:worker:heartbeat:host:1"]

        def hgetall(self, _key):  # noqa: ANN001
            return {
                "worker_id": "host:1",
                "hostname": "host",
                "pid": "1",
                "queue_name": "interactive",
                "topology": "split",
                "event": "heartbeat",
                "last_seen_at": datetime.now(timezone.utc).isoformat(),
            }

        def ttl(self, _key):  # noqa: ANN001
            return 170

    monkeypatch.delenv("ASTOCK_WORKER_EXPECTED_QUEUES", raising=False)
    monkeypatch.setattr(worker_health_service, "_redis_client", lambda: FakeRedis())

    snapshot = worker_health_service.worker_heartbeat_snapshot()

    assert snapshot["active_by_queue"]["interactive"] == 1
    assert snapshot["active_by_queue"]["alert"] == 0
    assert set(snapshot["missing_queues"]) == set(TASK_QUEUE_NAMES) - {"interactive"}


def test_missing_alert_queue_is_critical_even_when_other_workers_are_alive() -> None:
    from src.services.ops.system_health_service import _worker_heartbeat_status

    reasons: list[str] = []
    result = _worker_heartbeat_status(
        {
            "redis_available": True,
            "active_count": 5,
            "active_by_queue": {"interactive": 1, "alert": 0},
            "missing_queues": ["alert"],
        },
        reasons,
    )

    assert result["status"] == "CRITICAL"
    assert result["missing_queues"] == ["alert"]
    assert reasons == ["worker:missing_queues=['alert']"]


def test_split_worker_launcher_has_fixed_queue_threads_pools_and_application_names(tmp_path) -> None:
    probe = tmp_path / "python-probe"
    probe.write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$ASTOCK_WORKER_QUEUE|$DRAMATIQ_THREADS|$DB_POOL_SIZE|$DB_MAX_OVERFLOW|$PGOPTIONS|$*\"\n",
        encoding="utf-8",
    )
    probe.chmod(0o755)
    result = subprocess.run(
        ["bash", "scripts/run_dramatiq_worker.sh", "ingest"],
        check=True,
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "PYTHON": str(probe)},
    )

    assert result.stdout.startswith("ingest||2|0|")
    assert "-c application_name=worker-ingest" in result.stdout
    assert "src.workers.tasks --processes 1 --threads 3 --queues ingest" in result.stdout
    worker_script = Path("scripts/run_dramatiq_worker.sh").read_text(encoding="utf-8")
    assert re.search(
        r'-m dramatiq\s+\\\s*\n\s*src\.workers\.tasks\b.*?--queues\s+"\$queue_name"',
        worker_script,
        flags=re.DOTALL,
    )
    launcher = Path("scripts/run_dramatiq_workers.sh").read_text(encoding="utf-8")
    assert "queues=(interactive alert ingest llm backfill default)" in launcher
    assert '"$script_dir/run_dramatiq_worker.sh" &' in launcher
    assert "-m dramatiq" not in launcher
    scheduler = Path("scripts/run_scheduler.sh").read_text(encoding="utf-8")
    assert 'DB_POOL_SIZE="${SCHEDULER_DB_POOL_SIZE:-2}"' in scheduler
    assert 'DB_MAX_OVERFLOW="${SCHEDULER_DB_MAX_OVERFLOW:-0}"' in scheduler
    assert "-c application_name=scheduler" in scheduler
    assert re.search(r'-m\s+src\.schedulers\.runner\s*$', scheduler)
    assert set(TASK_QUEUE_NAMES) == {"interactive", "alert", "ingest", "llm", "backfill", "default"}
