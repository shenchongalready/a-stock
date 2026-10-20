"""stk_limit 同步 bug fix — sync_jobs column allowlist must cover _run_loop's progress columns.

Root cause (Codex real-DB): the ``sync_jobs`` allowlist was ``{status, error_message, finished_at,
updated_at}`` — ``updated_at`` is a phantom (no such column) and the real progress columns
``total_days/done_days/fail_days/total_rows`` were missing. ``_run_loop`` (runner.py) calls
``_update_job(total_days=total_units)`` at the very start of EVERY sync (backfill/incremental/repair,
dataset-agnostic), so ``require_columns`` raised "unsupported SQL column: total_days" and aborted
every _run_loop sync. stk_limit (zero history → first fresh backfill) merely surfaced it.
"""
from __future__ import annotations

import pytest

from src.infrastructure.sql_identifiers import ALLOWED_TABLE_COLUMNS, require_columns

pytestmark = pytest.mark.unit

# Every column _run_loop writes to sync_jobs via _update_job (runner.py:69/74/119/124/135).
_RUNNER_COLUMNS = {
    "status", "error_message", "finished_at",
    "total_days", "done_days", "fail_days", "total_rows",
}


def test_sync_jobs_allowlist_covers_every_runner_progress_column():
    # the bug: _update_job(total_days=...) raised; all 7 columns must now validate without raising
    assert sorted(require_columns("sync_jobs", _RUNNER_COLUMNS)) == sorted(_RUNNER_COLUMNS)


def test_sync_jobs_allowlist_adds_real_columns_drops_phantom():
    cols = ALLOWED_TABLE_COLUMNS["sync_jobs"]
    assert {"total_days", "done_days", "fail_days", "total_rows"} <= cols  # 4 real columns added
    assert "updated_at" not in cols  # phantom (no such sync_jobs column) removed


def test_sync_jobs_allowlist_still_guards_unknown_columns():
    # the allowlist must keep rejecting columns that are not real sync_jobs columns
    with pytest.raises(ValueError):
        require_columns("sync_jobs", ["dropped_table"])
