from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from src.infrastructure.tushare_client import MarketSyncPreconditionError, TushareClientError
from src.services.market import market_backfill_service
from src.services.market.market_backfill_parts import runner
from src.services.task_handler_parts import common as task_common


pytestmark = pytest.mark.unit


def test_market_sync_precondition_error_is_distinct_but_consumer_compatible(monkeypatch: pytest.MonkeyPatch) -> None:
    assert MarketSyncPreconditionError is not TushareClientError
    assert issubclass(MarketSyncPreconditionError, TushareClientError)
    monkeypatch.setattr(market_backfill_service.config_service, "is_system_tushare_configured", lambda: False)

    with pytest.raises(MarketSyncPreconditionError, match="Tushare missing"):
        market_backfill_service.run_incremental_sync()


def test_stale_running_job_is_failed_before_new_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    stale = {"id": 402, "status": "RUNNING", "started_at": datetime.now() - timedelta(hours=25)}
    running_rows = iter([stale, None])
    updates: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr(market_backfill_service, "_running_job", lambda: next(running_rows))
    monkeypatch.setattr(
        market_backfill_service,
        "pg_execute",
        lambda sql, params: updates.append((sql, params)) or 1,
    )

    assert market_backfill_service._running_job_with_stale_recovery() is None
    assert len(updates) == 1
    assert "status = 'FAILED'" in updates[0][0]
    assert updates[0][1]["job_id"] == 402
    assert updates[0][1]["error_message"] == "stale-running-reclaimed-before-new-sync"


def test_active_running_job_raises_local_precondition(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(market_backfill_service.config_service, "is_system_tushare_configured", lambda: True)
    monkeypatch.setattr(
        market_backfill_service,
        "_running_job",
        lambda: {"id": 403, "status": "RUNNING", "started_at": datetime.now()},
    )

    with pytest.raises(MarketSyncPreconditionError, match="another sync job is running"):
        market_backfill_service.run_incremental_sync()


def test_run_loop_terminalizes_escaping_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    updates: list[tuple[int, dict[str, object]]] = []
    monkeypatch.setattr(
        runner,
        "_run_loop_body",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("provider exploded")),
    )
    monkeypatch.setattr(runner, "_update_job", lambda job_id, **fields: updates.append((job_id, fields)))

    with pytest.raises(RuntimeError, match="provider exploded"):
        runner._run_loop(404, ["daily"], [date(2026, 8, 28)])

    assert updates == [
        (
            404,
            {
                "status": "FAILED",
                "error_message": "provider exploded",
                "finished_at": updates[0][1]["finished_at"],
            },
        )
    ]
    assert isinstance(updates[0][1]["finished_at"], datetime)


def test_sixty_nine_failed_units_cannot_finish_done(monkeypatch: pytest.MonkeyPatch) -> None:
    updates: list[dict[str, object]] = []
    monkeypatch.setattr(runner.config_service, "make_system_tushare_client", lambda timeout: object())
    monkeypatch.setattr(runner, "_ok_trade_dates", lambda _dataset: set())
    monkeypatch.setattr(runner, "_parallel_workers", lambda: 3)
    monkeypatch.setattr(runner, "_job_cancelled", lambda _job_id: False)
    monkeypatch.setattr(
        runner,
        "_process_one",
        lambda _client, dataset, trade_date: (dataset, trade_date, "FAIL", 0, "transport unavailable"),
    )
    monkeypatch.setattr(runner, "_update_job", lambda _job_id, **fields: updates.append(fields))
    days = [date(2026, 7, 29) + timedelta(days=offset) for offset in range(23)]

    runner._run_loop(405, ["daily", "daily_basic", "fund_daily"], days)

    terminal = updates[-1]
    assert terminal["status"] == "FAILED"
    assert terminal["done_days"] == 0
    assert terminal["fail_days"] == 69
    assert terminal["error_message"] == "69 of 69 sync units failed"


def test_task_finalizer_rejects_running_or_failed_inner_units(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(task_common, "is_task_cancellation_requested", lambda _task_id: False)
    with pytest.raises(RuntimeError, match="market sync job failed"):
        task_common._finalize_market_job(
            501,
            {
                "job_id": 405,
                "sync_job": {"status": "RUNNING", "done_days": 0, "fail_days": 69, "total_days": 69},
            },
        )

    with pytest.raises(RuntimeError, match="69 of 69 sync units failed"):
        task_common._finalize_market_job(
            502,
            {
                "job_id": 406,
                "sync_job": {
                    "status": "DONE",
                    "done_days": 0,
                    "fail_days": 69,
                    "total_days": 69,
                    "error_message": "69 of 69 sync units failed",
                },
            },
        )


def test_task_finalizer_keeps_no_trade_day_noop_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(task_common, "is_task_cancellation_requested", lambda _task_id: False)
    result = {"job_id": None, "trade_days": 0, "note": "no trade days in range"}
    assert task_common._finalize_market_job(503, result) is result
