from __future__ import annotations

import importlib.util
import inspect
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from src.api import system_routes
from src.api.auth_dependencies import admin_user
from src.infrastructure.task_execution_context import TaskLeaseLost
from src.repositories import attribution_snapshot_repository as repository
from src.services.account import attribution_input_version_service as input_versions
from src.services.account import attribution_snapshot_service as snapshots
from src.services.data_sync.task_execution_policy import (
    QUEUE_INTERACTIVE,
    get_task_execution_policy,
)
from src.services.ops.auth_service import CurrentUser


ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "alembic/versions/20260725_115_attribution_snapshot_v1.py"
SCHEMA = ROOT / "src/infrastructure/schema.py"


def _identity(**overrides):
    value = {
        "user_id": 7,
        "account_id": 9,
        "canonical_start_date": "2025-07-25",
        "canonical_end_date": "2026-07-25",
        "benchmark_index_code": "000300.SH",
        "methodology_version": "attribution_snapshot_v1",
        "is_default": False,
    }
    value.update(overrides)
    return value


def _evidence():
    return [
        {
            "domain": "factor_returns",
            "scope_key": "global",
            "generation": 3,
            "data_as_of": "2026-07-24",
            "writer_epoch": "epoch-b",
            "complete": True,
            "dirty": False,
        },
        {
            "domain": "account_trades",
            "scope_key": "user:7:account:9",
            "generation": 4,
            "data_as_of": "2026-07-20",
            "writer_epoch": "epoch-a",
            "complete": True,
            "dirty": False,
        },
    ]


def test_migration_115_has_six_tables_constraints_guards_and_analyze() -> None:
    source = MIGRATION.read_text()
    assert 'revision: str = "20260725_115"' in source
    assert 'down_revision: str | None = "20260723_114"' in source
    for table in (
        "attribution_snapshot_identities",
        "attribution_snapshot_versions",
        "attribution_snapshot_states",
        "attribution_snapshot_attempts",
        "attribution_input_generations",
        "attribution_input_dirty_guards",
    ):
        assert f'"{table}"' in source
        assert f'"{table}",' in source
    assert 'op.execute(f"ANALYZE {table}")' in source
    assert "uq_investment_accounts_id_user" in source
    assert "uq_attribution_snapshot_identity" in source
    assert "uq_attribution_snapshot_version_input" in source
    assert "fk_attribution_snapshot_state_current_identity" in source
    assert "idx_attribution_snapshot_attempts_running_lease" in source
    assert "status = 'running'" in source
    assert "idx_attribution_input_dirty_due" in source
    assert "cleared_at IS NULL" in source
    assert "REFERENCING NEW TABLE AS new_rows" in source
    assert "REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows" in source
    assert "ALLOW_LOSSY_DOWNGRADE_115" in source
    assert "LOSSY" in source
    assert "mark_attribution_input_dirty(text, text, text)" in source
    assert "mark_attribution_input_batch_pending(text, text)" in source
    assert "mark_attribution_global_input_dirty()" in source
    assert "TG_ARGV[0]" in source and "TG_ARGV[1]" in source
    assert 'next_epoch := input_batch || \':\' || txid_current()::text' in source
    assert "WHEN attribution_input_generations.complete" in source
    assert "ELSE attribution_input_generations.writer_epoch" in source
    assert "SET writer_epoch = batch.writer_epoch" in source
    assert "reject_attribution_snapshot_version_update()" in source


def test_migration_115_plpgsql_uses_driver_raw_sql_and_preserves_reasons(
    monkeypatch,
) -> None:
    spec = importlib.util.spec_from_file_location("migration_115_raw_ddl", MIGRATION)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    raw_sql: list[str] = []
    operation_sql: list[str] = []

    class Bind:
        def exec_driver_sql(self, sql):
            assert isinstance(sql, str)
            raw_sql.append(sql)

    def operation_execute(sql, *_args, **_kwargs):
        statement = str(sql)
        assert "CREATE OR REPLACE FUNCTION" not in statement
        operation_sql.append(statement)

    monkeypatch.setattr(migration.op, "get_bind", lambda: Bind())
    monkeypatch.setattr(migration.op, "execute", operation_execute)
    migration._install_immutability_guard()
    migration._install_input_dirty_triggers()

    assert len(raw_sql) == 7
    assert all("CREATE OR REPLACE FUNCTION" in sql for sql in raw_sql)
    assert operation_sql
    combined = "\n".join(raw_sql)
    for operation in ("insert", "update", "delete"):
        assert f"TG_TABLE_NAME || ':{operation}'" in combined
    assert {
        "reject_attribution_snapshot_version_update",
        "mark_attribution_input_dirty",
        "mark_attribution_account_insert_dirty",
        "mark_attribution_account_update_dirty",
        "mark_attribution_account_delete_dirty",
        "mark_attribution_input_batch_pending",
        "mark_attribution_global_input_dirty",
    } == {
        sql.split("CREATE OR REPLACE FUNCTION ", 1)[1].split("(", 1)[0].strip()
        for sql in raw_sql
    }
    assert "op.get_bind().exec_driver_sql(sql)" in inspect.getsource(
        migration._exec_plpgsql_function
    )


def test_migration_115_downgrade_is_fail_closed_before_any_ddl(monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("migration_115", MIGRATION)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    monkeypatch.delenv("ALLOW_LOSSY_DOWNGRADE_115", raising=False)
    calls: list[object] = []
    monkeypatch.setattr(
        migration.op,
        "execute",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )
    with pytest.raises(RuntimeError, match="LOSSY downgrade blocked"):
        migration.downgrade()
    assert calls == []


def test_schema_snapshot_owns_all_six_tables_and_indexes() -> None:
    from src.infrastructure.schema import CORE_SCHEMA_SQL, CORE_TABLES

    for table in (
        "attribution_snapshot_identities",
        "attribution_snapshot_versions",
        "attribution_snapshot_states",
        "attribution_snapshot_attempts",
        "attribution_input_generations",
        "attribution_input_dirty_guards",
    ):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in CORE_SCHEMA_SQL
        assert table in CORE_TABLES
    assert "idx_attribution_snapshot_attempts_running_lease" in CORE_SCHEMA_SQL
    assert "idx_attribution_input_dirty_due" in CORE_SCHEMA_SQL
    assert "uq_investment_accounts_id_user" in CORE_SCHEMA_SQL


def test_input_version_is_order_independent_and_binds_full_identity() -> None:
    identity = _identity()
    first = input_versions.encode_attribution_input_version(identity, _evidence())
    second = input_versions.encode_attribution_input_version(
        dict(reversed(list(identity.items()))),
        list(reversed(_evidence())),
    )
    assert first == second
    for field, changed in (
        ("user_id", 8),
        ("account_id", 10),
        ("canonical_start_date", "2025-07-24"),
        ("canonical_end_date", "2026-07-24"),
        ("benchmark_index_code", "000905.SH"),
        ("methodology_version", "v2"),
    ):
        assert (
            input_versions.encode_attribution_input_version(
                _identity(**{field: changed}),
                _evidence(),
            )
            != first
        )
    changed_evidence = _evidence()
    changed_evidence[0] = {**changed_evidence[0], "generation": 5}
    assert (
        input_versions.encode_attribution_input_version(identity, changed_evidence)
        != first
    )


def test_dirty_is_fail_closed_but_not_part_of_the_generation_digest(monkeypatch) -> None:
    evidence = _evidence()
    dirty = [{**row, "dirty": True} for row in evidence]
    assert input_versions.encode_attribution_input_version(_identity(), evidence) == (
        input_versions.encode_attribution_input_version(_identity(), dirty)
    )
    monkeypatch.setattr(
        input_versions,
        "resolve_attribution_input_version",
        lambda _identity: {
            "ready": False,
            "inputs": dirty,
            "input_version": "a" * 64,
        },
    )
    with pytest.raises(input_versions.AttributionInputsUnavailable):
        input_versions.require_attribution_input_version(_identity())


def test_generation_finalizer_updates_complete_then_clears_guard() -> None:
    statements: list[str] = []

    class Session:
        def execute(self, clause, _params=None):
            statements.append(" ".join(str(clause).split()))

    input_versions.finalize_input_generation_in_session(
        Session(),
        domain=input_versions.ACCOUNT_TRADES_DOMAIN,
        scope_key="user:7:account:9",
        data_as_of=date(2026, 7, 24),
        writer_epoch="writer-1",
    )
    assert len(statements) == 2
    assert "INSERT INTO attribution_input_generations" in statements[0]
    assert "complete = TRUE" in statements[0]
    assert "UPDATE attribution_input_dirty_guards" in statements[1]
    assert "cleared_at = now()" in statements[1]


def test_market_and_risk_batch_members_share_all_or_none_ready_barrier() -> None:
    statements: list[tuple[str, dict]] = []

    class Session:
        def execute(self, clause, params=None):
            statements.append((" ".join(str(clause).split()), dict(params or {})))

    input_versions.finalize_input_generation_in_session(
        Session(),
        domain=input_versions.FACTOR_RETURNS_DOMAIN,
        data_as_of=date(2026, 7, 24),
    )
    assert len(statements) == 2
    member_sql, member_params = statements[0]
    ready_sql, ready_params = statements[1]

    assert "WITH locked_batch AS MATERIALIZED" in member_sql
    assert "FOR UPDATE" in member_sql
    assert "UPDATE attribution_input_generations member" in member_sql
    assert "member.writer_epoch = locked_batch.writer_epoch" in member_sql
    assert "UPDATE attribution_input_dirty_guards" in member_sql
    assert "SELECT updated_member.writer_epoch" in member_sql
    assert "required AS" not in member_sql

    assert "WITH locked_batch AS MATERIALIZED" in ready_sql
    assert "FOR UPDATE" in ready_sql
    assert "required AS" in ready_sql
    assert "generation.writer_epoch = locked_batch.writer_epoch" in ready_sql
    assert "guard.domain IS NULL" in ready_sql
    assert "OR generation.domain = :domain" not in ready_sql
    assert "HAVING COUNT(*) = (SELECT COUNT(*) FROM required)" in ready_sql
    assert "UPDATE attribution_input_generations batch" in ready_sql
    assert "AND NOT batch.complete" in ready_sql
    assert "EXISTS (SELECT 1 FROM completed)" in ready_sql
    assert "updated_member" not in ready_sql

    assert member_params == ready_params
    assert ready_params["batch_domain"] == input_versions.RISK_BATCH_DOMAIN
    assert all(
        member in ready_params["members"]
        for member in input_versions.RISK_BATCH_MEMBERS
    )
    assert set(input_versions.MARKET_BATCH_MEMBERS) == {
        input_versions.TRADE_CALENDAR_DOMAIN,
        input_versions.DAILY_QUOTES_DOMAIN,
        input_versions.ADJ_FACTORS_DOMAIN,
        input_versions.INDEX_CONSTITUENTS_DOMAIN,
        input_versions.ATTRIBUTION_MARKET_RETURNS_DOMAIN,
    }
    assert set(input_versions.RISK_BATCH_MEMBERS) == {
        input_versions.FACTOR_EXPOSURES_DOMAIN,
        input_versions.FACTOR_RETURNS_DOMAIN,
        input_versions.SPECIFIC_RETURNS_DOMAIN,
        input_versions.FACTOR_COVARIANCE_DOMAIN,
        input_versions.SPECIFIC_RISK_DOMAIN,
    }


def test_generation_writer_keeps_fact_and_both_batch_phases_in_one_session(
    monkeypatch,
) -> None:
    statements: list[str] = []
    sessions: list[object] = []

    class Result:
        def fetchall(self):
            return [{"id": 1}]

    class Session:
        def execute(self, clause, _params=None):
            statements.append(" ".join(str(clause).split()))
            return Result()

    session = Session()

    @contextmanager
    def fake_session_scope():
        sessions.append(session)
        yield session

    monkeypatch.setattr(input_versions, "session_scope", fake_session_scope)
    assert (
        input_versions.execute_generation_write(
            sql="UPDATE factor_exposures SET factor_value = 0 RETURNING id",
            params={},
            domain=input_versions.FACTOR_EXPOSURES_DOMAIN,
            data_as_of=date(2026, 7, 24),
        )
        == 1
    )
    assert sessions == [session]
    assert len(statements) == 3
    assert statements[0].startswith("UPDATE factor_exposures")
    assert "UPDATE attribution_input_generations member" in statements[1]
    assert "UPDATE attribution_input_generations batch" in statements[2]


def test_source_global_domains_form_one_exact_batch_partition() -> None:
    spec = importlib.util.spec_from_file_location("migration_115_partition", MIGRATION)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    memberships = [
        member
        for members in (
            input_versions.MARKET_BATCH_MEMBERS,
            input_versions.RISK_BATCH_MEMBERS,
        )
        for member in members
    ]
    assert len(memberships) == len(set(memberships))
    assert set(memberships) == set(input_versions.SOURCE_GLOBAL_DOMAINS)
    assert migration._GLOBAL_INPUT_BATCHES == {
        member: batch
        for batch, members in (
            (
                input_versions.MARKET_BATCH_DOMAIN,
                input_versions.MARKET_BATCH_MEMBERS,
            ),
            (
                input_versions.RISK_BATCH_DOMAIN,
                input_versions.RISK_BATCH_MEMBERS,
            ),
        )
        for member in members
    }


def test_global_trigger_binds_member_domain_from_trigger_argument() -> None:
    migration = MIGRATION.read_text()
    function_body = migration.split(
        "CREATE OR REPLACE FUNCTION mark_attribution_global_input_dirty()", 1
    )[1].split("$$;", 1)[0]
    assert "member.domain = TG_ARGV[0]" in function_body
    assert "member.domain = input_domain" not in function_body
    assert "batch.domain = TG_ARGV[1]" in function_body
    assert (
        "EXECUTE FUNCTION "
        "mark_attribution_global_input_dirty('{domain}', '{batch}')"
    ) in migration


def test_batch_barrier_epoch_reference_cases_match_two_statement_sql() -> None:
    migration = MIGRATION.read_text()
    finalizer = inspect.getsource(input_versions._finalize_batch_member_in_session)

    assert "WHEN attribution_input_generations.complete" in migration
    assert "THEN attribution_input_generations.generation + 1" in migration
    assert "ELSE attribution_input_generations.generation" in migration
    assert "OR attribution_input_generations.writer_epoch IS NULL" in migration
    assert "ELSE attribution_input_generations.writer_epoch" in migration
    assert finalizer.count("session.execute(") == 2
    assert "data-modifying CTEs share one statement snapshot" in finalizer
    assert "generation.writer_epoch = locked_batch.writer_epoch" in finalizer
    assert "FOR UPDATE" in finalizer
    assert "AND NOT batch.complete" in finalizer
    assert "WHEN CAST(:data_as_of AS date) IS NULL" in finalizer
    assert "GREATEST(member.data_as_of, CAST(:data_as_of AS date))" in finalizer

    members = input_versions.MARKET_BATCH_MEMBERS
    state = {
        "generation": 1,
        "epoch": "market_batch:old",
        "complete": True,
        "members": {
            member: {"epoch": "market_batch:old", "complete": True}
            for member in members
        },
    }

    def begin(epoch: str) -> str:
        if state["complete"]:
            state["generation"] += 1
            state["epoch"] = epoch
        elif state["epoch"] is None:
            state["epoch"] = epoch
        state["complete"] = False
        return str(state["epoch"])

    def finish(member: str, epoch: str) -> bool:
        state["members"][member] = {"epoch": epoch, "complete": True}
        ready = all(
            item["complete"] and item["epoch"] == state["epoch"]
            for item in state["members"].values()
        )
        transitioned = ready and not state["complete"]
        if transitioned:
            state["complete"] = True
        return transitioned

    epoch_two = begin("market_batch:2")
    assert epoch_two == "market_batch:2"
    assert state["generation"] == 2

    # A first or middle member commit cannot publish a mixed old/new batch.
    assert finish(members[0], epoch_two) is False
    assert state["complete"] is False
    assert finish(members[1], epoch_two) is False
    assert state["complete"] is False

    # Retrying the same incomplete epoch neither advances generation nor forks it.
    assert begin("market_batch:retry") == epoch_two
    assert state["generation"] == 2

    for member in members[2:-1]:
        assert finish(member, epoch_two) is False
    # FOR UPDATE serializes contenders; the CAS permits one READY transition.
    assert finish(members[-1], epoch_two) is True
    assert finish(members[-1], epoch_two) is False

    # A later source write starts a fresh epoch; old member epochs cannot satisfy it.
    epoch_three = begin("market_batch:3")
    assert epoch_three == "market_batch:3"
    assert state["generation"] == 3
    assert finish(members[-1], epoch_three) is False
    for member in members[:-1]:
        transitioned = finish(member, epoch_three)
    assert transitioned is True
    assert state["complete"] is True


def test_first_batch_member_commit_cannot_make_incomplete_batch_ready(monkeypatch) -> None:
    inputs = [
        {
            "domain": member,
            "scope_key": "global",
            "generation": 4,
            "data_as_of": "2026-07-24",
            "writer_epoch": "risk-batch:41" if index == 0 else "risk-batch:40",
            "complete": True,
            "dirty": False,
        }
        for index, member in enumerate(input_versions.RISK_BATCH_MEMBERS)
    ]
    inputs.append(
        {
            "domain": input_versions.RISK_BATCH_DOMAIN,
            "scope_key": "global",
            "generation": 9,
            "data_as_of": "2026-07-23",
            "writer_epoch": "risk-batch:41",
            "complete": False,
            "dirty": True,
        }
    )
    monkeypatch.setattr(
        input_versions,
        "resolve_attribution_input_version",
        lambda _identity: {
            "ready": False,
            "inputs": inputs,
            "input_version": "b" * 64,
        },
    )
    with pytest.raises(
        input_versions.AttributionInputsUnavailable,
        match="risk_batch:global",
    ):
        input_versions.require_attribution_input_version(_identity())


def test_input_domain_closure_and_central_writer_hooks_are_present() -> None:
    migration = MIGRATION.read_text()
    assert set(input_versions.ACCOUNT_DOMAINS) == {
        "account_trades",
        "account_cash_flows",
    }
    assert set(input_versions.SOURCE_GLOBAL_DOMAINS) == {
        "trade_calendar",
        "ts_daily_quotes",
        "ts_adj_factors",
        "index_constituents",
        "attribution_market_returns",
        "factor_exposures",
        "factor_returns",
        "specific_returns",
        "factor_covariance",
        "specific_risk",
    }
    assert set(input_versions.GLOBAL_DOMAINS) == {
        *input_versions.SOURCE_GLOBAL_DOMAINS,
        input_versions.MARKET_BATCH_DOMAIN,
        input_versions.RISK_BATCH_DOMAIN,
    }
    for table in input_versions.SOURCE_GLOBAL_DOMAINS:
        assert f'"{table}": "{table}"' in migration
    for member in input_versions.MARKET_BATCH_MEMBERS:
        assert f'"{member}": "market_batch"' in migration
    for member in input_versions.RISK_BATCH_MEMBERS:
        assert f'"{member}": "risk_batch"' in migration
    assert 'for table in ("account_trades", "account_cash_flows"):' in migration
    assert "CREATE TRIGGER trg_{table}_attribution_" in migration
    for path, marker in (
        ("src/services/account/trade_write.py", "finalize_input_generation_in_session"),
        (
            "src/repositories/timescale_historical_quote_write_mixin.py",
            "finalize_input_generation_in_session",
        ),
        (
            "src/services/market/market_backfill_parts/jobs.py",
            "finalize_input_generation_in_session",
        ),
        (
            "src/services/data_sync/data_foundation_service.py",
            "finalize_input_generation_in_session",
        ),
        (
            "src/services/data_sync/daily_returns_service.py",
            "finalize_input_generation_in_session",
        ),
        (
            "src/repositories/risk_model_repository_parts/factor_exposures.py",
            "execute_generation_write",
        ),
        (
            "src/repositories/risk_model_repository_parts/factor_returns.py",
            "execute_generation_write",
        ),
        (
            "src/repositories/risk_model_repository_parts/factor_covariance.py",
            "execute_generation_write",
        ),
        (
            "src/repositories/risk_model_repository_parts/specific.py",
            "execute_generation_write",
        ),
    ):
        assert marker in (ROOT / path).read_text()


def test_admin_preparation_checks_target_account_before_input_version(monkeypatch) -> None:
    calls: list[tuple[str, int, int]] = []
    monkeypatch.setattr(
        snapshots,
        "assert_account_owned",
        lambda user_id, account_id: calls.append(("owner", user_id, account_id)),
    )

    def resolve(identity):
        calls.append(("input", identity["user_id"], identity["account_id"]))
        return {
            "identity": input_versions.normalize_snapshot_identity(identity),
            "ready": True,
            "input_version": "a" * 64,
        }

    monkeypatch.setattr(snapshots, "require_attribution_input_version", resolve)
    prepared = snapshots.prepare_attribution_snapshot_refresh(
        user_id=7,
        account_id=9,
        start_date="2025-07-25",
        end_date="2026-07-25",
        benchmark_index_code="000300.SH",
        methodology_version="attribution_snapshot_v1",
    )
    assert calls == [("owner", 7, 9), ("input", 7, 9)]
    assert prepared["task_payload"]["input_version"] == "a" * 64


def test_task_policy_is_interactive_120_second_full_input_single_flight() -> None:
    policy = get_task_execution_policy(snapshots.TASK_TYPE)
    assert policy.queue_name == QUEUE_INTERACTIVE
    assert policy.statement_timeout_ms == 30_000
    base = _identity(input_version="a" * 64)
    from src.services.data_sync.task_execution_policy import ConcurrencyKeyContext

    one = policy.concurrency_key(
        ConcurrencyKeyContext(
            task_type=snapshots.TASK_TYPE,
            payload=base,
            created_by_user_id=99,
            account_id=9,
            idempotency_key=None,
        )
    )
    two = policy.concurrency_key(
        ConcurrencyKeyContext(
            task_type=snapshots.TASK_TYPE,
            payload={**base, "input_version": "b" * 64},
            created_by_user_id=99,
            account_id=9,
            idempotency_key=None,
        )
    )
    assert one and two and one != two
    assert snapshots.TASK_TIMEOUT_SECONDS == 120
    assert snapshots.TASK_MAX_RETRIES == 1


def test_worker_publishes_only_after_same_input_and_live_owner(monkeypatch) -> None:
    resolved = {
        "identity": _identity(),
        "ready": True,
        "input_version": "a" * 64,
        "data_as_of": "2026-07-24",
        "inputs": _evidence(),
    }
    monkeypatch.setattr(snapshots, "require_attribution_input_version", lambda _payload: resolved)
    monkeypatch.setattr(snapshots, "ensure_snapshot_identity", lambda _identity: {"id": 41})
    monkeypatch.setattr(
        snapshots,
        "claim_snapshot_attempt",
        lambda **_kwargs: {
            "claimed": True,
            "generation": 2,
            "attempt": {"id": 51},
        },
    )
    renewals: list[dict] = []
    monkeypatch.setattr(
        snapshots,
        "renew_snapshot_claim",
        lambda **kwargs: renewals.append(kwargs) or True,
    )
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda _stage: None)
    monkeypatch.setattr(
        snapshots,
        "compute_account_attribution_canonical",
        lambda **_kwargs: {
            "internal": {"status": "ok", "periods": []},
            "public": {"available": True},
            "coverage": {
                "complete_periods": 1,
                "total_periods": 1,
                "missing_periods": 0,
            },
        },
    )
    published: list[dict] = []

    def publish(**kwargs):
        published.append(kwargs)
        return {
            "id": 61,
            "input_version": "a" * 64,
            "internal_checksum": kwargs["internal_checksum"],
            "public_checksum": kwargs["public_checksum"],
            "availability": kwargs["availability"],
        }

    monkeypatch.setattr(snapshots, "publish_snapshot_version", publish)
    result = snapshots.run_attribution_snapshot_task(
        11,
        {**_identity(), "input_version": "a" * 64},
    )
    assert len(renewals) == 2
    assert len(published) == 1
    assert published[0]["generation"] == 2
    assert published[0]["owner_token"]
    assert result == {
        "identity_id": 41,
        "version_id": 61,
        "input_version": "a" * 64,
        "internal_checksum": published[0]["internal_checksum"],
        "public_checksum": published[0]["public_checksum"],
        "availability": "complete",
    }
    assert "internal_result" not in result and "public_result" not in result


def test_worker_changed_input_or_stale_publish_never_reports_success(monkeypatch) -> None:
    before = {
        "identity": _identity(),
        "ready": True,
        "input_version": "a" * 64,
        "data_as_of": None,
        "inputs": _evidence(),
    }
    calls = iter((before, {**before, "input_version": "b" * 64}))
    monkeypatch.setattr(snapshots, "require_attribution_input_version", lambda _payload: next(calls))
    monkeypatch.setattr(snapshots, "ensure_snapshot_identity", lambda _identity: {"id": 1})
    monkeypatch.setattr(
        snapshots,
        "claim_snapshot_attempt",
        lambda **_kwargs: {"claimed": True, "generation": 1, "attempt": {"id": 2}},
    )
    monkeypatch.setattr(snapshots, "renew_snapshot_claim", lambda **_kwargs: True)
    monkeypatch.setattr(snapshots, "task_checkpoint", lambda _stage: None)
    monkeypatch.setattr(
        snapshots,
        "compute_account_attribution_canonical",
        lambda **_kwargs: {
            "internal": {},
            "public": {"available": False},
            "coverage": {
                "complete_periods": 0,
                "total_periods": 0,
                "missing_periods": 0,
            },
        },
    )
    failed: list[dict] = []
    monkeypatch.setattr(snapshots, "capture_task_exception", lambda *_a, **_k: "safe")
    monkeypatch.setattr(
        snapshots,
        "finish_snapshot_attempt",
        lambda **kwargs: failed.append(kwargs) or True,
    )
    monkeypatch.setattr(
        snapshots,
        "publish_snapshot_version",
        lambda **_kwargs: pytest.fail("changed input must not publish"),
    )
    with pytest.raises(RuntimeError, match="changed during"):
        snapshots.run_attribution_snapshot_task(
            11,
            {**_identity(), "input_version": "a" * 64},
        )
    assert failed and failed[0]["status"] == "failed"

    monkeypatch.setattr(snapshots, "require_attribution_input_version", lambda _payload: before)
    monkeypatch.setattr(snapshots, "publish_snapshot_version", lambda **_kwargs: None)
    with pytest.raises(TaskLeaseLost):
        snapshots.run_attribution_snapshot_task(
            12,
            {**_identity(), "input_version": "a" * 64},
        )


def test_repository_publish_rolls_back_stale_owner_and_retention_is_bounded() -> None:
    source = inspect.getsource(repository)
    publish = inspect.getsource(repository.publish_snapshot_version)
    cleanup = inspect.getsource(repository.cleanup_attribution_snapshots)
    assert "raise _StaleSnapshotClaim" in publish
    assert "except _StaleSnapshotClaim" in publish
    assert "claim_generation = :generation" in publish
    assert "owner_token = :owner_token" in publish
    assert "lease_expires_at > now()" in publish
    assert "LIMIT :limit" in cleanup
    assert "SKIP LOCKED" in cleanup
    assert "current_version_id" in cleanup and "previous_version_id" in cleanup
    assert "('queued', 'running')" in cleanup
    assert "INTERVAL '90 days'" in cleanup
    assert "INTERVAL '180 days'" in cleanup
    assert "WHERE version.identity_id = identity.id" in cleanup
    assert "WHERE attempt.identity_id = identity.id" in cleanup
    assert "UPDATE attribution_snapshot_versions" not in source


def test_claim_rechecks_same_input_after_owner_wait_before_creating_attempt() -> None:
    source = inspect.getsource(repository.claim_snapshot_attempt)
    claim_update = source.index("UPDATE attribution_snapshot_states")
    second_version_read = source.index(
        "SELECT *\n                FROM attribution_snapshot_versions",
        claim_update,
    )
    attempt_insert = source.index("INSERT INTO attribution_snapshot_attempts")
    assert claim_update < second_version_read < attempt_insert
    assert source.count("FROM attribution_snapshot_versions") == 2
    assert "SET owner_token = NULL" in source[second_version_read:attempt_insert]


def test_claim_takeover_closes_only_expired_running_attempts_before_new_attempt() -> None:
    source = inspect.getsource(repository.claim_snapshot_attempt)
    claim_update = source.index("UPDATE attribution_snapshot_states")
    lease_lost_update = source.index("SET status = 'lease_lost'", claim_update)
    attempt_insert = source.index("INSERT INTO attribution_snapshot_attempts")
    assert claim_update < lease_lost_update < attempt_insert
    takeover_sql = source[lease_lost_update:attempt_insert]
    assert "finished_at = now()" in takeover_sql
    assert "identity_id = :identity_id" in takeover_sql
    assert "status = 'running'" in takeover_sql
    assert "lease_expires_at <= now()" in takeover_sql
    assert "lease_expires_at > now()" not in takeover_sql


def test_publish_preserves_latest_usable_version_across_unavailable_runs() -> None:
    publish = inspect.getsource(repository.publish_snapshot_version)
    state_update = publish[publish.index("UPDATE attribution_snapshot_states") :]
    assert "last_good.availability" in state_update
    assert "IN ('complete', 'partial')" in state_update
    assert "THEN current_version_id" in state_update
    assert "ELSE previous_version_id" in state_update

    current = ("v1", "complete")
    previous = None
    for new in (("v2", "unavailable"), ("v3", "unavailable")):
        if current[1] in {"complete", "partial"}:
            previous = current[0]
        current = new
    assert current == ("v3", "unavailable")
    assert previous == "v1"
    assert "previous_version_id" in inspect.getsource(
        repository.cleanup_attribution_snapshots
    )


def test_admin_shadow_route_projects_task_and_keeps_payload_internal(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)
    app.dependency_overrides[admin_user] = lambda: CurrentUser(
        id=99,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: {
            "task_payload": {**_identity(), "input_version": "a" * 64},
            "canonical_idempotency_key": "attribution-snapshot:canonical",
        },
    )
    internal = {
        "id": 71,
        "status": "queued",
        "payload": {"secret": "internal"},
        "execution_token": "token",
        "worker_id": "worker",
        "lease_expires_at": "later",
        "run_generation": 3,
    }
    monkeypatch.setattr(system_routes, "create_task_run", lambda **_kwargs: internal)
    monkeypatch.setattr(system_routes, "enqueue_task_run", lambda _task_id: {"message_id": "m1"})
    monkeypatch.setattr(system_routes, "get_task_run", lambda _task_id: internal)
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
            "benchmark_index_code": "000300.SH",
            "methodology_version": "attribution_snapshot_v1",
        },
    )
    assert response.status_code == 200
    task = response.json()["data"]["task"]
    assert task["payload"] is None
    for field in ("execution_token", "worker_id", "lease_expires_at", "run_generation"):
        assert field not in task
    assert internal["payload"] == {"secret": "internal"}


@pytest.mark.parametrize(
    "status",
    ["queued", "running", "failed", "succeeded", "cancelled"],
)
def test_admin_client_key_rejects_every_cross_canonical_status_before_write(
    monkeypatch,
    status: str,
) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)
    app.dependency_overrides[admin_user] = lambda: CurrentUser(
        id=99,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    prepared_payload = {**_identity(), "input_version": "a" * 64}
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: {
            "task_payload": prepared_payload,
            "canonical_idempotency_key": "unused",
        },
    )
    existing = {
        "id": 71,
        "task_type": snapshots.TASK_TYPE,
        "status": status,
        "payload": {**prepared_payload, "account_id": 10},
        "created_by_user_id": 99,
        "account_id": 10,
        "error_code": "DISPATCH_FAILED" if status == "failed" else None,
    }
    monkeypatch.setattr(
        system_routes,
        "get_task_run_by_idempotency_key",
        lambda key: existing
        if key == "attribution-snapshot-client:client-key"
        else None,
    )
    monkeypatch.setattr(
        system_routes,
        "create_task_run",
        lambda **_kwargs: pytest.fail("canonical conflict must perform zero task writes"),
    )
    monkeypatch.setattr(
        system_routes,
        "enqueue_task_run",
        lambda _task_id: pytest.fail("canonical conflict must not dispatch"),
    )
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
            "idempotency_key": "client-key",
        },
    )
    assert response.status_code == 409
    assert "different parameters" in response.json()["detail"]


@pytest.mark.parametrize("status", ["running", "failed", "succeeded"])
def test_admin_client_key_same_canonical_reuses_all_terminal_classes(
    monkeypatch,
    status: str,
) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)
    app.dependency_overrides[admin_user] = lambda: CurrentUser(
        id=99,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    prepared_payload = {**_identity(), "input_version": "a" * 64}
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: {
            "task_payload": prepared_payload,
            "canonical_idempotency_key": "unused",
        },
    )
    existing = {
        "id": 72,
        "task_type": snapshots.TASK_TYPE,
        "status": status,
        "payload": prepared_payload,
        "created_by_user_id": 99,
        "account_id": 9,
    }
    monkeypatch.setattr(
        system_routes,
        "get_task_run_by_idempotency_key",
        lambda _key: existing,
    )
    monkeypatch.setattr(system_routes, "create_task_run", lambda **_kwargs: existing)
    monkeypatch.setattr(system_routes, "get_task_run", lambda _task_id: existing)
    monkeypatch.setattr(system_routes, "task_run_should_dispatch", lambda _task: False)
    monkeypatch.setattr(
        system_routes,
        "enqueue_task_run",
        lambda _task_id: pytest.fail("same-canonical reuse must not dispatch"),
    )
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
            "idempotency_key": "client-key",
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["task"]["id"] == 72
    assert response.json()["data"]["dispatch"] is None


def test_admin_client_key_detects_terminal_winner_inserted_after_precheck(
    monkeypatch,
) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)
    app.dependency_overrides[admin_user] = lambda: CurrentUser(
        id=99,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    prepared_payload = {**_identity(), "input_version": "a" * 64}
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: {
            "task_payload": prepared_payload,
            "canonical_idempotency_key": "unused",
        },
    )
    monkeypatch.setattr(
        system_routes,
        "get_task_run_by_idempotency_key",
        lambda _key: None,
    )
    race_winner = {
        "id": 73,
        "task_type": snapshots.TASK_TYPE,
        "status": "succeeded",
        "payload": {**prepared_payload, "canonical_end_date": "2026-07-24"},
        "created_by_user_id": 99,
        "account_id": 9,
    }
    monkeypatch.setattr(
        system_routes,
        "create_task_run",
        lambda **_kwargs: race_winner,
    )
    monkeypatch.setattr(
        system_routes,
        "enqueue_task_run",
        lambda _task_id: pytest.fail("race loser must not dispatch"),
    )
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
            "idempotency_key": "client-key",
        },
    )
    assert response.status_code == 409
    assert "existing_task_id=73" in response.json()["detail"]


@pytest.mark.parametrize("status_code", [401, 403])
def test_admin_shadow_route_rejects_anonymous_and_regular_user_before_handler(
    monkeypatch,
    status_code: int,
) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)

    def reject():
        raise HTTPException(status_code=status_code, detail="denied")

    app.dependency_overrides[admin_user] = reject
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: pytest.fail("authorization must run before handler"),
    )
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
        },
    )
    assert response.status_code == status_code


@pytest.mark.parametrize(
    ("error", "status_code", "detail"),
    [
        (LookupError("investment account not found"), 404, "investment account not found"),
        (
            input_versions.AttributionInputsUnavailable("dirty"),
            409,
            "attribution snapshot inputs are not ready",
        ),
    ],
)
def test_admin_shadow_route_maps_account_and_input_failures(
    monkeypatch,
    error: Exception,
    status_code: int,
    detail: str,
) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)
    app.dependency_overrides[admin_user] = lambda: CurrentUser(
        id=99,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: (_ for _ in ()).throw(error),
    )
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
        },
    )
    assert response.status_code == status_code
    assert response.json() == {"detail": detail}


def test_admin_shadow_existing_task_is_not_dispatched_again(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)
    app.dependency_overrides[admin_user] = lambda: CurrentUser(
        id=99,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: {
            "task_payload": {**_identity(), "input_version": "a" * 64},
            "canonical_idempotency_key": "attribution-snapshot:canonical",
        },
    )
    task = {"id": 71, "status": "running", "payload": {"internal": True}}
    monkeypatch.setattr(system_routes, "create_task_run", lambda **_kwargs: task)
    monkeypatch.setattr(system_routes, "task_run_should_dispatch", lambda _task: False)
    monkeypatch.setattr(
        system_routes,
        "enqueue_task_run",
        lambda _task_id: pytest.fail("reused task must not be dispatched"),
    )
    monkeypatch.setattr(system_routes, "get_task_run", lambda _task_id: task)
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
        },
    )
    assert response.status_code == 200
    assert response.json()["data"]["dispatch"] is None
    assert response.json()["data"]["task"]["payload"] is None


def test_admin_shadow_dispatch_failure_marks_same_task_with_safe_reference(
    monkeypatch,
) -> None:
    app = FastAPI()
    app.include_router(system_routes.router)
    app.dependency_overrides[admin_user] = lambda: CurrentUser(
        id=99,
        username="admin",
        display_name=None,
        email=None,
        role="ADMIN",
        status="ACTIVE",
    )
    monkeypatch.setattr(
        system_routes,
        "prepare_attribution_snapshot_refresh",
        lambda **_kwargs: {
            "task_payload": {**_identity(), "input_version": "a" * 64},
            "canonical_idempotency_key": "attribution-snapshot:canonical",
        },
    )
    task = {"id": 71, "status": "queued", "created": True, "payload": {"internal": True}}
    monkeypatch.setattr(system_routes, "create_task_run", lambda **_kwargs: task)
    monkeypatch.setattr(system_routes, "task_run_should_dispatch", lambda _task: True)
    monkeypatch.setattr(
        system_routes,
        "enqueue_task_run",
        lambda _task_id: (_ for _ in ()).throw(RuntimeError("broker secret")),
    )
    reference = "Task dispatch failed. Reference: TASK-ERR-" + ("A" * 32)
    monkeypatch.setattr(
        system_routes,
        "capture_task_exception",
        lambda *_args, **_kwargs: reference,
    )
    failures: list[tuple[int, dict]] = []
    monkeypatch.setattr(
        system_routes,
        "mark_task_failed",
        lambda task_id, **kwargs: failures.append((task_id, kwargs)),
    )
    response = TestClient(app).post(
        "/admin/analytics/portfolio/attribution/snapshot-refresh",
        json={
            "user_id": 7,
            "account_id": 9,
            "start_date": "2025-07-25",
            "end_date": "2026-07-25",
        },
    )
    assert response.status_code == 503
    assert response.json() == {"detail": reference}
    assert failures == [
        (
            71,
            {
                "error_code": "DISPATCH_FAILED",
                "error_summary": reference,
            },
        )
    ]


def test_worker_control_halt_records_attempt_without_publish(monkeypatch) -> None:
    resolved = {
        "identity": _identity(),
        "ready": True,
        "input_version": "a" * 64,
        "data_as_of": None,
        "inputs": _evidence(),
    }
    monkeypatch.setattr(snapshots, "require_attribution_input_version", lambda _payload: resolved)
    monkeypatch.setattr(snapshots, "ensure_snapshot_identity", lambda _identity: {"id": 1})
    monkeypatch.setattr(
        snapshots,
        "claim_snapshot_attempt",
        lambda **_kwargs: {"claimed": True, "generation": 3, "attempt": {"id": 4}},
    )
    lost = TaskLeaseLost(task_id=11, stage="before_compute")
    monkeypatch.setattr(
        snapshots,
        "task_checkpoint",
        lambda _stage: (_ for _ in ()).throw(lost),
    )
    terminals: list[dict] = []
    monkeypatch.setattr(
        snapshots,
        "finish_snapshot_attempt",
        lambda **kwargs: terminals.append(kwargs) or True,
    )
    monkeypatch.setattr(
        snapshots,
        "compute_account_attribution_canonical",
        lambda **_kwargs: pytest.fail("halted worker must not compute"),
    )
    monkeypatch.setattr(
        snapshots,
        "publish_snapshot_version",
        lambda **_kwargs: pytest.fail("halted worker must not publish"),
    )
    with pytest.raises(TaskLeaseLost):
        snapshots.run_attribution_snapshot_task(
            11,
            {**_identity(), "input_version": "a" * 64},
        )
    assert len(terminals) == 1
    assert terminals[0]["identity_id"] == 1
    assert terminals[0]["attempt_id"] == 4
    assert terminals[0]["generation"] == 3
    assert terminals[0]["owner_token"]
    assert terminals[0]["status"] == "lease_lost"
    assert terminals[0]["error_code"] == "TASK_LEASE_LOST"


def test_only_new_route_is_admin_shadow_and_user_attribution_route_is_untouched() -> None:
    matches = [
        route
        for route in system_routes.router.routes
        if isinstance(route, APIRoute)
        and route.path == "/admin/analytics/portfolio/attribution/snapshot-refresh"
    ]
    assert len(matches) == 1
    assert matches[0].methods == {"POST"}
    dependencies = [dependency.call for dependency in matches[0].dependant.dependencies]
    assert admin_user in dependencies
    analytics_source = (
        ROOT / "src/api/analytics_routes.py"
    ).read_text()
    assert "snapshot-refresh" not in analytics_source
