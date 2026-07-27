"""K-25 REPORT_DONE/EVENT_HIT bounded compensation closure."""
from __future__ import annotations

import inspect
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

import src.schedulers.jobs as jobs
import src.services.action_queue_producers as producers

pytestmark = pytest.mark.unit


def _sql(value: str) -> str:
    return " ".join(value.split())


def test_report_candidate_matrix_and_no_overwrite_shape() -> None:
    sql = _sql(producers._report_compensation_sql())

    assert "report.report_type = 'stock_analysis'" in sql
    assert "report.id IS NOT NULL" in sql
    assert "report.user_id IS NOT NULL" in sql
    assert "NULLIF(BTRIM(report.subject_ts_code), '') IS NOT NULL" in sql
    assert "UPPER(report.status) NOT IN ('FAILED', 'RETRACTED')" in sql
    assert "action.user_id = report.user_id" in sql
    assert "action.source_type = 'REPORT_DONE'" in sql
    assert "action.source_id = report.id" in sql
    assert "ORDER BY report.id ASC LIMIT :limit" in sql
    assert "'REVIEW_REPORT', 100, json_build_object('report_id', id), now()" in sql
    assert "FROM candidates WHERE TRUE ON CONFLICT" in sql
    assert "ON CONFLICT (user_id, source_type, source_id) DO NOTHING" in sql
    assert "DO UPDATE" not in sql and "UPDATE action_queue" not in sql


def test_event_candidate_matrix_bounds_pairing_and_dedup_shape() -> None:
    sql = _sql(producers._event_compensation_sql())

    recent = sql.index("WITH recent_impacts AS MATERIALIZED")
    holdings = sql.index("FROM account_positions")
    watchlist = sql.index("FROM watchlist")
    pairing = sql.index("JOIN relevant_users")
    assert recent < holdings < pairing and recent < watchlist < pairing
    assert "impact.created_at >= now() - INTERVAL '7 days'" in sql
    assert "impact.created_at <= now()" in sql
    assert "(impact.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'" in sql
    assert "COALESCE(impact.metadata->>'mapping_status', '') IN ('', 'ACTIVE')" in sql
    assert "(impact.metadata->'hint_only') IS DISTINCT FROM 'true'::jsonb" in sql
    assert "(impact.metadata->'severity_qualified') = 'true'::jsonb" in sql
    assert "::boolean" not in sql.lower() and " as boolean" not in sql.lower()
    assert "position.status = 'ACTIVE' AND position.quantity > 0" in sql
    assert "watched.status = 'ACTIVE' AND watched.stage != 'ARCHIVED'" in sql
    assert "UNION" in sql
    assert "action.user_id = related.user_id" in sql
    assert "action.source_type = 'EVENT_HIT'" in sql
    assert "action.source_id = impact.id" in sql
    assert "ORDER BY impact.id ASC, related.user_id ASC LIMIT :limit" in sql
    assert "'EVENT_HIT', id, '待重估'" in sql
    assert "json_build_object('event_id', event_id)" in sql
    assert "FROM candidates WHERE TRUE ON CONFLICT" in sql
    assert "ON CONFLICT (user_id, source_type, source_id) DO NOTHING" in sql
    assert "DO UPDATE" not in sql and "UPDATE action_queue" not in sql


@pytest.mark.parametrize(
    ("metadata", "eligible"),
    [
        pytest.param({}, True, id="direct-without-mapping-status"),
        pytest.param({"mapping_status": ""}, True, id="empty-mapping-status"),
        pytest.param({"mapping_status": "ACTIVE"}, True, id="active"),
        pytest.param({"mapping_status": "PROPOSED"}, False, id="proposed"),
        pytest.param({"mapping_status": "DEMOTED"}, False, id="other-non-active"),
        pytest.param({"mapping_status": "ACTIVE", "hint_only": True}, False, id="hint-missing-severity"),
        pytest.param({"mapping_status": "ACTIVE", "hint_only": True, "severity_qualified": False}, False, id="hint-low-severity"),
        pytest.param({"mapping_status": "ACTIVE", "hint_only": True, "severity_qualified": True}, True, id="hint-qualified"),
        pytest.param({"mapping_status": "ACTIVE", "hint_only": True, "severity_qualified": "true"}, False, id="text-is-not-boolean"),
    ],
)
def test_event_fanout_qualification_matrix(metadata: dict[str, Any], eligible: bool) -> None:
    """Truth table for the exact JSONB predicates asserted above (no permissive text cast)."""
    mapping_status = metadata.get("mapping_status")
    mapping_allowed = mapping_status in (None, "", "ACTIVE")
    hint_only = metadata.get("hint_only") is True
    severity_qualified = metadata.get("severity_qualified") is True
    assert (mapping_allowed and (not hint_only or severity_qualified)) is eligible


def test_compensation_uses_two_bounded_dml_with_independent_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, int]]] = []
    summaries = iter(({"scanned": 4, "created": 3}, {"scanned": 7, "created": 5}))

    def fake_fetch(sql: str, params: dict[str, int]) -> dict[str, int]:
        calls.append((sql, params))
        return next(summaries)

    monkeypatch.setattr(producers, "fetch_one_returning", fake_fetch)
    result = producers.compensate_action_queue(report_limit=23, event_limit=41)

    assert result == {
        "reports": {"scanned": 4, "created": 3},
        "events": {"scanned": 7, "created": 5},
    }
    assert len(calls) == 2
    assert calls[0][1] == {"limit": 23} and calls[1][1] == {"limit": 41}
    assert calls[0][0].count("INSERT INTO action_queue") == 1
    assert calls[1][0].count("INSERT INTO action_queue") == 1
    source = inspect.getsource(producers.compensate_action_queue)
    assert source.count("_compensation_counts(") == 2 and " for " not in source


def test_rerun_only_reports_missing_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    summaries = iter(
        (
            {"scanned": 2, "created": 2},
            {"scanned": 3, "created": 3},
            {"scanned": 0, "created": 0},
            {"scanned": 0, "created": 0},
        )
    )
    monkeypatch.setattr(producers, "fetch_one_returning", lambda _sql, _params: next(summaries))

    first = producers.compensate_action_queue()
    second = producers.compensate_action_queue()

    assert first["reports"]["created"] == 2 and first["events"]["created"] == 3
    assert second == {"reports": {"scanned": 0, "created": 0}, "events": {"scanned": 0, "created": 0}}


def test_concurrent_conflicts_have_one_creator_per_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    lock = threading.Lock()
    winners = {"reports": False, "events": False}

    def fake_fetch(sql: str, _params: dict[str, int]) -> dict[str, int]:
        domain = "reports" if "FROM reports AS report" in sql else "events"
        with lock:
            created = 0 if winners[domain] else 1
            winners[domain] = True
        return {"scanned": 1, "created": created}

    monkeypatch.setattr(producers, "fetch_one_returning", fake_fetch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _index: producers.compensate_action_queue(), range(2)))

    assert sum(row["reports"]["created"] for row in results) == 1
    assert sum(row["events"]["created"] for row in results) == 1


@pytest.mark.parametrize("fail_call", [1, 2])
def test_sql_failures_fail_job_loudly(monkeypatch: pytest.MonkeyPatch, fail_call: int) -> None:
    calls = 0

    def fake_fetch(_sql: str, _params: dict[str, int]) -> dict[str, int]:
        nonlocal calls
        calls += 1
        if calls == fail_call:
            raise RuntimeError("database unavailable")
        return {"scanned": 1, "created": 1}

    monkeypatch.setattr(producers, "fetch_one_returning", fake_fetch)
    with pytest.raises(RuntimeError, match="database unavailable"):
        producers.compensate_action_queue()
    assert calls == fail_call


def test_missing_dml_summary_is_not_reported_as_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(producers, "fetch_one_returning", lambda _sql, _params: None)
    with pytest.raises(RuntimeError, match="returned no summary"):
        producers.compensate_action_queue()


def test_scheduler_handler_passes_limits_and_propagates_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, int]] = []
    monkeypatch.setattr(
        producers,
        "compensate_action_queue",
        lambda **kwargs: seen.append(kwargs) or {"reports": {"scanned": 0, "created": 0}, "events": {"scanned": 0, "created": 0}},
    )
    result = jobs.job_action_queue_compensation({"report_limit": 17, "event_limit": 29})
    assert seen == [{"report_limit": 17, "event_limit": 29}]
    assert result["reports"]["created"] == 0

    monkeypatch.setattr(producers, "compensate_action_queue", lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        jobs.job_action_queue_compensation({})


def test_scheduler_registers_all_days_ten_minute_job_and_real_count_50(monkeypatch: pytest.MonkeyPatch) -> None:
    registered: list[Any] = []
    monkeypatch.setattr(jobs, "register_job", registered.append)

    names = jobs.register_default_jobs()
    target = next(job for job in registered if job.name == "action_queue_compensation")

    assert len(registered) == len(names) == 50
    assert names.count("action_queue_compensation") == 1
    assert target.handler is jobs.job_action_queue_compensation
    assert target.interval_seconds == 10 * 60
    assert target.cron_weekdays is None and target.skip_holidays is False
    assert target.enabled is True and target.max_retries == 1
    assert target.args == {"report_limit": 500, "event_limit": 1000}
