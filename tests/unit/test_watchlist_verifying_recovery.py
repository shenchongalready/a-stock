"""K-26 bounded recovery for VERIFYING watchlist rows."""
from __future__ import annotations

import inspect
from typing import Any

import pytest

import src.schedulers.jobs as jobs
import src.services.watchlist_stage_service as stages

pytestmark = pytest.mark.unit


def _sql(value: str) -> str:
    return " ".join(value.split())


def test_report_hook_loss_uses_authoritative_document_and_verified_cas() -> None:
    sql = _sql(stages._VERIFYING_TO_VERIFIED_SQL)

    assert "FROM report_documents AS document" in sql
    assert "FROM reports" not in sql
    assert "document.user_id = watched.user_id" in sql
    assert "UPPER(BTRIM(document.subject_ts_code)) = UPPER(BTRIM(watched.ts_code))" in sql
    assert "document.report_type = 'stock_analysis'" in sql
    assert "UPPER(document.status) <> 'RETRACTED'" in sql
    assert "watched.status = 'ACTIVE' AND watched.stage = 'VERIFYING'" in sql
    assert "SET stage = 'VERIFIED'" in sql
    assert sql.count("UPDATE watchlist") == 1
    assert "ORDER BY watched.id ASC LIMIT :limit FOR UPDATE OF watched SKIP LOCKED" in sql
    assert "RETURNING watched.id" in sql


def test_document_fact_is_scoped_to_the_current_verifying_round_in_both_dmls() -> None:
    verified_sql = _sql(stages._VERIFYING_TO_VERIFIED_SQL)
    candidate_sql = _sql(stages._VERIFYING_TO_CANDIDATE_SQL)
    round_gate = (
        "document.created_at >= "
        "COALESCE(watched.stage_changed_at, watched.updated_at, watched.created_at)"
    )

    assert verified_sql.count(round_gate) == 1
    assert candidate_sql.count(round_gate) == 1
    assert "generated_at" not in verified_sql and "generated_at" not in candidate_sql
    assert verified_sql.index("EXISTS (SELECT 1 FROM report_documents") < verified_sql.index(round_gate)
    assert candidate_sql.index("NOT EXISTS (SELECT 1 FROM report_documents") < candidate_sql.index(round_gate)


@pytest.mark.parametrize(
    ("document_created_at", "stage_at", "belongs_to_round"),
    [(99, 100, False), (100, 100, True), (101, 100, True)],
    ids=["historical-before-stage", "equal-stage-boundary", "after-stage"],
)
def test_document_current_round_boundary_is_inclusive(
    document_created_at: int,
    stage_at: int,
    belongs_to_round: bool,
) -> None:
    assert (document_created_at >= stage_at) is belongs_to_round
    assert "document.created_at >= COALESCE(" in _sql(stages._VERIFYING_TO_VERIFIED_SQL)


def test_reentered_stock_ignores_document_from_archived_lifecycle() -> None:
    archived_round_document_created_at = 100
    reentered_verifying_stage_at = 200

    assert archived_round_document_created_at < reentered_verifying_stage_at
    candidate_sql = _sql(stages._VERIFYING_TO_CANDIDATE_SQL)
    assert "NOT EXISTS (SELECT 1 FROM report_documents" in candidate_sql
    assert "document.created_at >= COALESCE(watched.stage_changed_at" in candidate_sql


def test_candidate_sql_encodes_owner_code_round_active_and_grace_matrix() -> None:
    sql = _sql(stages._VERIFYING_TO_CANDIDATE_SQL)

    # Cross-owner/code and historical terminal tasks cannot become this round's latest task.
    assert sql.count("task_type = 'report.stock_analysis'") == 2
    assert sql.count("created_by_user_id = verifying.user_id") == 2
    assert sql.count("payload->>'ts_code'") == 2
    assert "task.created_at >= verifying.stage_at - make_interval(secs => :task_link_lookback_seconds)" in sql
    assert "SELECT DISTINCT ON (verifying.id)" in sql
    assert "ORDER BY verifying.id, task.created_at DESC, task.id DESC" in sql
    assert "LATERAL" not in sql

    # Any active canonical task blocks recovery; only terminal/current-round facts may act immediately.
    assert "active_task.status IN ('queued', 'running')" in sql
    assert "active_task.watchlist_id IS NULL" in sql
    assert "latest_task.status IN ('failed', 'cancelled')" in sql
    assert "latest_task.status IS NULL OR latest_task.status = 'succeeded'" in sql
    assert "< now() - make_interval(secs => :grace_seconds)" in sql
    assert "<= now() - make_interval" not in sql  # exactly two hours is still protected

    # Report fact wins; non-ACTIVE and higher-stage rows cannot be selected or CAS-updated.
    assert "NOT EXISTS (SELECT 1 FROM report_documents AS document" in sql
    assert "UPPER(document.status) <> 'RETRACTED'" in sql
    assert sql.count("watched.status = 'ACTIVE'") == 3
    assert sql.count("watched.stage = 'VERIFYING'") == 3
    assert "SET stage = 'CANDIDATE'" in sql
    assert sql.count("UPDATE watchlist") == 1
    assert "ORDER BY watched.id ASC LIMIT :limit FOR UPDATE OF watched SKIP LOCKED" in sql


@pytest.mark.parametrize(
    ("case", "required_fragment"),
    [
        ("failed-current-round", "latest_task.status IN ('failed', 'cancelled')"),
        ("cancelled-current-round", "latest_task.status IN ('failed', 'cancelled')"),
        ("queued-blocks", "active_task.status IN ('queued', 'running')"),
        ("running-blocks", "active_task.status IN ('queued', 'running')"),
        ("no-task-after-grace", "latest_task.status IS NULL"),
        ("succeeded-without-document-after-grace", "latest_task.status = 'succeeded'"),
        ("old-task-is-not-current-round", ":task_link_lookback_seconds"),
        ("retracted-document-is-not-a-fact", "document.status) <> 'RETRACTED'"),
    ],
)
def test_recovery_qualification_closure_is_explicit(case: str, required_fragment: str) -> None:
    assert case  # readable matrix id in failure output
    assert required_fragment in _sql(stages._VERIFYING_TO_CANDIDATE_SQL)


def test_two_bounded_dmls_return_split_counts_and_preserve_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def fake_returning(sql: str, params: dict[str, Any]) -> dict[str, int]:
        calls.append((sql, params))
        return {"changed": 2 if sql is stages._VERIFYING_TO_VERIFIED_SQL else 3}

    monkeypatch.setattr(stages, "fetch_one_returning", fake_returning)
    result = stages.recover_verifying_watchlist(
        verified_limit=17,
        candidate_limit=29,
        grace_seconds=7200,
    )

    assert result == {"verified": 2, "recovered": 3}
    assert calls == [
        (stages._VERIFYING_TO_VERIFIED_SQL, {"limit": 17}),
        (
            stages._VERIFYING_TO_CANDIDATE_SQL,
            {"limit": 29, "grace_seconds": 7200, "task_link_lookback_seconds": 300},
        ),
    ]
    source = inspect.getsource(stages.recover_verifying_watchlist)
    assert "for " not in source and "while " not in source
    assert source.count("_recovery_changed_count(") == 2


def test_second_scan_counts_zero_after_first_cas_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    counts = iter((1, 1, 0, 0))
    monkeypatch.setattr(stages, "fetch_one_returning", lambda *_args, **_kwargs: {"changed": next(counts)})

    assert stages.recover_verifying_watchlist() == {"verified": 1, "recovered": 1}
    assert stages.recover_verifying_watchlist() == {"verified": 0, "recovered": 0}
    assert "SKIP LOCKED" in stages._VERIFYING_TO_VERIFIED_SQL
    assert "SKIP LOCKED" in stages._VERIFYING_TO_CANDIDATE_SQL


@pytest.mark.parametrize("failed_call", [1, 2])
def test_any_sql_failure_is_fail_loud(monkeypatch: pytest.MonkeyPatch, failed_call: int) -> None:
    calls = 0

    def fail_selected(*_args: Any, **_kwargs: Any) -> dict[str, int]:
        nonlocal calls
        calls += 1
        if calls == failed_call:
            raise RuntimeError("database unavailable")
        return {"changed": 0}

    monkeypatch.setattr(stages, "fetch_one_returning", fail_selected)
    with pytest.raises(RuntimeError, match="database unavailable"):
        stages.recover_verifying_watchlist()
    assert calls == failed_call


def test_scheduler_handler_passes_limits_and_failure_through(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, int]] = []
    monkeypatch.setattr(
        stages,
        "recover_verifying_watchlist",
        lambda **kwargs: seen.append(kwargs) or {"verified": 4, "recovered": 5},
    )

    result = jobs.job_watchlist_verifying_recovery(
        {"verified_limit": 17, "candidate_limit": 29, "grace_seconds": 99}
    )
    assert result == {"verified": 4, "recovered": 5}
    assert seen == [{"verified_limit": 17, "candidate_limit": 29, "grace_seconds": 99}]
    assert "create_task_run" not in inspect.getsource(jobs.job_watchlist_verifying_recovery)

    monkeypatch.setattr(
        stages,
        "recover_verifying_watchlist",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    with pytest.raises(RuntimeError, match="boom"):
        jobs.job_watchlist_verifying_recovery({})


def test_scheduler_registers_all_days_ten_minute_recovery_and_real_count_50(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registered: list[Any] = []
    monkeypatch.setattr(jobs, "register_job", registered.append)

    names = jobs.register_default_jobs()
    target = next(job for job in registered if job.name == "watchlist_verifying_recovery")

    assert len(registered) == len(names) == 50
    assert names.count("watchlist_verifying_recovery") == 1
    assert target.handler is jobs.job_watchlist_verifying_recovery
    assert target.interval_seconds == 10 * 60
    assert target.cron_weekdays is None and target.skip_holidays is False
    assert target.enabled is True and target.max_retries == 1
    assert target.args == {"verified_limit": 500, "candidate_limit": 500, "grace_seconds": 7200}
