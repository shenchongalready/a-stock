from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest

from src.api import system_routes
from src.repositories import timescale_historical_quote_write_mixin as quote_writes
from src.services.data_sync import data_sync_strategy_service as sync_strategy
from src.services.market import market_signal_coverage_service as signal_coverage
from src.services.market.market_backfill_parts import runner as backfill_runner
from src.services.task_handler_parts import market as market_handler


pytestmark = pytest.mark.unit


class _RecordingSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: Any, _params: Any = None) -> Any:
        sql = str(statement)
        self.statements.append(sql)
        if "SELECT status FROM data_coverage_summary_state" in sql:
            return _RowsResult([{"status": "PENDING"}])
        return _RowsResult([])


class _RowsResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> "_RowsResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def one_or_none(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


@pytest.mark.parametrize(
    ("rows", "minimum_rows", "reason"),
    [
        ([], 1, "row_count_below_threshold"),
        ([{"ts_code": "000001.SZ"}], 2, "row_count_below_threshold"),
        ([{"ts_code": "000001.SZ"}, {"close": 10}], 1, "missing_ts_code"),
        ([{"ts_code": "000001.SZ"}, {"ts_code": "000001.sz"}], 2, "duplicate_ts_code"),
        ([{"ts_code": "000001.SZ"}], 1, "missing_required_field"),
    ],
)
def test_incomplete_market_snapshot_is_rejected_before_delete(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any]],
    minimum_rows: int,
    reason: str,
) -> None:
    entered = False

    @contextmanager
    def fake_scope():
        nonlocal entered
        entered = True
        yield _RecordingSession()

    monkeypatch.setattr(quote_writes, "session_scope", fake_scope)

    with pytest.raises(quote_writes.IncompleteMarketSnapshotError, match=reason):
        quote_writes.TimescaleHistoricalQuoteWriteMixin().replace_daily_quotes_for_date(
            trade_date=date(2026, 7, 16),
            rows=rows,
            minimum_rows=minimum_rows,
        )

    assert entered is False


@pytest.mark.parametrize("method_name", ["replace_daily_quotes_for_date", "replace_daily_basic_for_date"])
def test_complete_market_snapshot_replaces_at_inclusive_boundary(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
) -> None:
    session = _RecordingSession()

    @contextmanager
    def fake_scope():
        yield session

    monkeypatch.setattr(quote_writes, "session_scope", fake_scope)
    rows = [
        {"ts_code": code, "open": 10, "high": 11, "low": 9, "close": 10, "pre_close": 10}
        for code in ("000001.SZ", "000002.SZ")
    ]

    written = getattr(quote_writes.TimescaleHistoricalQuoteWriteMixin(), method_name)(
        trade_date=date(2026, 7, 16),
        rows=rows,
        minimum_rows=2,
    )

    assert written == 2
    source_statements = [sql for sql in session.statements if "ts_daily_" in sql and "coverage" not in sql]
    delete_index = next(i for i, sql in enumerate(source_statements) if sql.lstrip().startswith("DELETE FROM"))
    insert_index = next(i for i, sql in enumerate(source_statements) if sql.lstrip().startswith("INSERT INTO"))
    assert "RETURNING ts_code" in source_statements[delete_index]
    assert delete_index < insert_index


def test_backfill_marks_incomplete_snapshot_suspect_without_write(monkeypatch: pytest.MonkeyPatch) -> None:
    progress: list[tuple[str, int]] = []
    monkeypatch.setattr(
        backfill_runner,
        "_mark_progress",
        lambda _ds, _day, status, rows, _error: progress.append((status, rows)),
    )
    monkeypatch.setattr(backfill_runner, "_fetch_dataset", lambda *_args: [{"ts_code": "000001.SZ"}])

    def reject(_day: date, _rows: list[dict[str, Any]]) -> int:
        raise quote_writes.IncompleteMarketSnapshotError(
            row_count=1,
            minimum_rows=3000,
            reason="row_count_below_threshold",
        )

    monkeypatch.setitem(backfill_runner._WRITER, "daily", reject)

    result = backfill_runner._process_one(object(), "daily", date(2026, 7, 16))

    assert result[2:4] == ("SUSPECT", 1)
    assert progress == [("RUNNING", 0), ("SUSPECT", 1)]


@pytest.mark.parametrize("dry_run", [True, False])
def test_market_signal_route_copies_dry_run_into_task_payload(
    monkeypatch: pytest.MonkeyPatch,
    dry_run: bool,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create_task_run(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"id": 81, "status": "succeeded"}

    monkeypatch.setattr(system_routes, "create_task_run", fake_create_task_run)
    monkeypatch.setattr(system_routes, "get_task_run", lambda _task_id: None)

    system_routes.market_signal_backfill_async(
        system_routes.MarketSignalBackfillRequest(dry_run=dry_run),
        _=object(),
    )

    assert captured["payload"]["dry_run"] is dry_run


@pytest.mark.parametrize("dry_run", [True, False])
def test_market_signal_handler_honors_payload_dry_run(
    monkeypatch: pytest.MonkeyPatch,
    dry_run: bool,
) -> None:
    captured: dict[str, Any] = {}

    def fake_run(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"dry_run": kwargs["dry_run"]}

    monkeypatch.setattr(market_handler, "run_market_signal_backfill", fake_run)
    monkeypatch.setattr(market_handler, "is_task_cancellation_requested", lambda _task_id: False)

    result = market_handler._market_signal_backfill_task(91, {"dry_run": dry_run, "fund_flow_workers": 1})

    assert captured["dry_run"] is dry_run
    assert result["dry_run"] is dry_run


def test_market_signal_handler_defaults_missing_dry_run_to_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_run(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {"dry_run": kwargs["dry_run"]}

    monkeypatch.setattr(market_handler, "run_market_signal_backfill", fake_run)
    monkeypatch.setattr(market_handler, "is_task_cancellation_requested", lambda _task_id: False)

    result = market_handler._market_signal_backfill_task(92, {"fund_flow_workers": 1})

    assert captured["dry_run"] is True
    assert result["dry_run"] is True


def test_automatic_baseline_signal_backfill_explicitly_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sync_strategy,
        "read_materialized_coverage_facts",
        lambda: {
            "available": True,
            "snapshot": {
                "history_baseline": {
                    "start_date": "2026-07-01",
                    "latest_date": "2026-07-16",
                    "quote_entities": 500,
                },
                "datasets": [
                    {
                        "policy": {"key": "stock_fund_flow_daily"},
                        "recommended_action": "backfill_history_from_baseline",
                    }
                ],
            },
        },
    )

    plan = sync_strategy.build_data_backfill_plan(max_symbols=500)
    action = next(item for item in plan["actions"] if item["task_type"] == "market.signal_backfill")

    assert action["action_id"] == "market_signal_backfill_from_baseline"
    assert action["payload"]["dry_run"] is False


def test_market_signal_dry_run_does_not_call_any_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "actions": [
            {"dataset": "stock_fund_flow_daily"},
            {"dataset": "dragon_tiger_details"},
            {"dataset": "ths_hot_stocks"},
        ]
    }
    monkeypatch.setattr(signal_coverage, "build_market_signal_backfill_plan", lambda **_kwargs: plan)

    def unexpected_write(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("dry-run reached a market-signal writer")

    monkeypatch.setattr(signal_coverage, "_execute_fund_flow_action", unexpected_write)
    monkeypatch.setattr(signal_coverage, "fetch_dragon_tiger", unexpected_write)
    monkeypatch.setattr(signal_coverage, "fetch_hot_stocks", unexpected_write)

    result = signal_coverage.run_market_signal_backfill(dry_run=True)

    assert result == {"dry_run": True, "plan": plan, "results": []}


def test_market_signal_explicit_false_executes_writer(monkeypatch: pytest.MonkeyPatch) -> None:
    action = {"dataset": "stock_fund_flow_daily", "action": "backfill", "ts_code": "000001.SZ"}
    plan = {"actions": [action]}
    writes: list[dict[str, Any]] = []
    monkeypatch.setattr(signal_coverage, "build_market_signal_backfill_plan", lambda **_kwargs: plan)
    monkeypatch.setattr(signal_coverage.config_service, "get_system_tushare_parallel_workers", lambda _value: 1)
    monkeypatch.setattr(
        signal_coverage,
        "_execute_fund_flow_action",
        lambda item: writes.append(item) or {"dataset": item["dataset"], "written": 1},
    )
    monkeypatch.setattr(signal_coverage, "build_market_signal_coverage_report", lambda **_kwargs: {"status": "ready"})

    result = signal_coverage.run_market_signal_backfill(
        dry_run=False,
        include_dragon_tiger=False,
        include_hot_snapshot=False,
        fund_flow_workers=1,
    )

    assert writes == [action]
    assert result["dry_run"] is False
    assert result["results"] == [{"dataset": "stock_fund_flow_daily", "written": 1}]
