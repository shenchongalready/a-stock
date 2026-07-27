"""PA-5-1-redo Step 2: coverage-summary probe + refresh (pure unit, no DB).

The 3 hypertable readiness probes (daily_quotes/daily_basic/adj_factors) now read the
materialized ``data_coverage_summary`` instead of scanning the hypertable. These tests prove:
  * the summary read feeds the SAME tail logic → output is byte-identical to the old
    COUNT(*) probe for the same {row_count, earliest, latest};
  * a missing summary row → count=0 → FAIL "no data" (bootstrap-not-run / empty case);
  * non-hypertable branches are untouched (still query SQL, never read the summary);
  * refresh runs one transaction per table (DELETE + INSERT…GROUP BY), whitelisted to the
    3 hypertables;
  * the refresh task is registered for the post-market pipeline.

The real-DB byte-identical round-trip + refresh pg_locks are命门 verified live (execution record).
"""
from __future__ import annotations

import contextlib
from datetime import date, timedelta

import pytest

import src.services.stock.stock_data_quality_service as probe_mod
import src.services.data_sync.data_coverage_summary_service as cov_mod

pytestmark = pytest.mark.unit


_DAILY_QUOTES_SPEC = next(s for s in probe_mod.TABLES if s["table"] == "daily_quotes")
_FIN_SPEC = next(s for s in probe_mod.TABLES if s["table"] == "financial_indicators")


# ---------------------------------------------------------------------------
# probe: 3 hypertable branches read the summary, identical tail
# ---------------------------------------------------------------------------

def test_probe_reads_summary_and_output_matches_count_probe(monkeypatch) -> None:
    """Same {row_count, earliest, latest} from the summary → identical item as the old probe."""
    recent = date.today() - timedelta(days=3)  # within max_ok_days=7 → OK
    summary_row = {"row_count": 42, "earliest": date(2020, 1, 2), "latest": recent, "updated_at": None}

    captured: dict = {}

    def fake_read(table_name: str, ts_code: str):
        captured["args"] = (table_name, ts_code)
        return dict(summary_row)

    monkeypatch.setattr(probe_mod, "read_coverage_summary", fake_read)
    # if the hypertable SQL path were taken it would hit the DB — fail loudly instead
    monkeypatch.setattr(probe_mod, "session_scope", _boom_scope())

    item = probe_mod._coverage_item("600000.SH", _DAILY_QUOTES_SPEC)

    assert captured["args"] == ("ts_daily_quotes", "600000.SH")  # read by hypertable name + code
    assert item["table"] == "ts_daily_quotes"                    # display_table preserved
    assert item["row_count"] == 42
    assert item["earliest"] == "2020-01-02"
    assert item["latest"] == recent.isoformat()
    assert item["age_days"] == 3
    assert item["status"] == "OK"
    # tail logic unchanged → byte-identical to computing directly from the same row
    assert item["status"] == probe_mod._status(count=42, age_days=3, ok=7, warn=30)
    assert item["reason"] == probe_mod._reason(status="OK", count=42, age_days=3, spec=_DAILY_QUOTES_SPEC)


@pytest.mark.parametrize(
    "age, expected",
    [(7, "OK"), (8, "WARN"), (30, "WARN"), (31, "FAIL")],  # daily_quotes ok=7 warn=30 boundaries
)
def test_probe_summary_status_boundaries(monkeypatch, age, expected) -> None:
    """Summary-backed branch applies the SAME age thresholds as the old probe tail."""
    latest = date.today() - timedelta(days=age)
    monkeypatch.setattr(
        probe_mod, "read_coverage_summary",
        lambda t, c: {"row_count": 100, "earliest": date(2018, 1, 1), "latest": latest},
    )
    monkeypatch.setattr(probe_mod, "session_scope", _boom_scope())
    item = probe_mod._coverage_item("600000.SH", _DAILY_QUOTES_SPEC)
    assert item["age_days"] == age
    assert item["status"] == expected


def test_probe_missing_summary_row_is_pending(monkeypatch) -> None:
    """沿革:原断言 miss=FAIL "no data"(缓存缺读成数据缺=谎)——DP-P0-1 契约④刻意反转:
    summary 未物化 → PENDING(不参与评分/不进 blocking·调用方返 pending+异步刷新)。"""
    monkeypatch.setattr(probe_mod, "read_coverage_summary", lambda t, c: None)
    monkeypatch.setattr(probe_mod, "session_scope", _boom_scope())

    item = probe_mod._coverage_item("600000.SH", _DAILY_QUOTES_SPEC)

    assert item["row_count"] is None  # 未知≠0(诚实缺失)
    assert item["earliest"] is None
    assert item["latest"] is None
    assert item["age_days"] is None
    assert item["status"] == "PENDING"
    assert "缓存缺" in item["reason"] and "异步刷新" in item["reason"]


def test_probe_non_hypertable_branch_does_not_read_summary(monkeypatch) -> None:
    """financial_indicators still goes through SQL; read_coverage_summary is never called."""
    def boom_read(*_a, **_k):  # pragma: no cover - must not be called
        raise AssertionError("non-hypertable branch must not read the coverage summary")

    monkeypatch.setattr(probe_mod, "read_coverage_summary", boom_read)
    monkeypatch.setattr(probe_mod, "session_scope", _row_scope({"row_count": 8, "earliest": date(2024, 3, 31), "latest": date(2025, 3, 31)}))

    item = probe_mod._coverage_item("600000.SH", _FIN_SPEC)
    assert item["table"] == "financial_indicators"
    assert item["row_count"] == 8


# ---------------------------------------------------------------------------
# refresh: bounded bootstrap orchestration, whitelisted
# ---------------------------------------------------------------------------

def test_refresh_bootstraps_natural_months_per_table(monkeypatch) -> None:
    rebuilt: list[tuple[str, date]] = []
    monkeypatch.setattr(cov_mod, "bootstrap_ownership", _ownership(True))
    monkeypatch.setattr(cov_mod, "_claim_bootstrap", lambda _name, rebuild: True)
    monkeypatch.setattr(cov_mod, "_legacy_bounds", lambda _name: (date(2026, 1, 31), date(2026, 3, 1)))
    monkeypatch.setattr(cov_mod, "_rebuild_month", lambda name, bucket: rebuilt.append((name, bucket)))
    monkeypatch.setattr(cov_mod, "_cutover_table", lambda _name: 7)

    result = cov_mod.refresh_data_coverage_summary()

    assert result["tables"] == list(cov_mod.COVERAGE_TABLES)
    assert result["refreshed"] == {name: 7 for name in cov_mod.COVERAGE_TABLES}
    assert rebuilt == [
        (name, bucket)
        for name in cov_mod.COVERAGE_TABLES
        for bucket in (date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1))
    ]


def test_refresh_whitelists_table_names(monkeypatch) -> None:
    claimed: list[str] = []
    monkeypatch.setattr(cov_mod, "bootstrap_ownership", _ownership(True))
    monkeypatch.setattr(cov_mod, "_claim_bootstrap", lambda name, rebuild: claimed.append(name) or False)

    # unknown table is ignored; only the whitelisted one runs
    result = cov_mod.refresh_data_coverage_summary(tables=["ts_daily_basic", "ts_daily_quotes; DROP TABLE x"])
    assert result["tables"] == ["ts_daily_basic"]
    assert claimed == ["ts_daily_basic"]


def test_refresh_task_is_registered() -> None:
    import src.services.task_handler_parts.snapshots  # noqa: F401 — registers handlers
    from src.services.task_handler_parts.registry import get_task_handler

    assert get_task_handler("data.coverage_summary_refresh") is not None


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

class _RecSession:
    def __init__(self, calls: list) -> None:
        self._calls = calls

    def execute(self, sql, params=None):
        self._calls.append((str(sql), params))
        return _Result()


class _Result:
    rowcount = 0

    def mappings(self):
        return self

    def one(self):  # pragma: no cover - SQL path tests use _row_scope instead
        return {}


def _ownership(value: bool):
    @contextlib.contextmanager
    def owner(_table_name: str):
        yield value

    return owner


def _boom_scope():
    @contextlib.contextmanager
    def _scope():
        raise AssertionError("hypertable SQL path must not run for summary-backed branches")
        yield  # pragma: no cover
    return _scope


def _row_scope(row: dict):
    @contextlib.contextmanager
    def _scope():
        yield _OneRowSession(row)
    return _scope


class _OneRowSession:
    def __init__(self, row: dict) -> None:
        self._row = row

    def execute(self, sql, params=None):
        return _OneRowResult(self._row)


class _OneRowResult:
    def __init__(self, row: dict) -> None:
        self._row = row

    def mappings(self):
        return self

    def one(self):
        return dict(self._row)
