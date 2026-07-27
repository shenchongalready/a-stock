"""Differential equivalence bench for run_unit_claim_loop (CONSOLIDATE-001 P3c).

The fundamental_gap cutover's six-check equivalence is proven here against a
faithful in-memory data_sync_units double (test-DB stand-in: claim with
PENDING/FAILED + attempt_count<max gating, single-row mark, status counts). A
verbatim copy of the pre-refactor gap claim-into-pool loop runs side-by-side with
run_unit_claim_loop on identical seeds; we assert ① unit state transitions row by
row ② the run_one "target writes" ③ the orchestration outcome (≙ summary inputs)
④ crash-resume (cancel → leftover PENDING/RUNNING reclaimable → second run drains
to the same terminal state) ⑤ retry attempt_count trajectory ⑥ before/after
snapshots — plus the claim ``limit`` batching the 性能铁律 pins.
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

import pytest

from src.services.data_sync import unit_runner
from src.services.data_sync.unit_runner import run_parallel_pool, run_unit_claim_loop, run_unit_replan_loop

pytestmark = pytest.mark.unit

_TRACKED = ("status", "attempt_count", "max_attempts", "error_code", "rows_fetched", "rows_written", "started", "finished")


class FakeUnits:
    """In-memory data_sync_units double with the claim/mark/reclaim semantics
    that matter for orchestration equivalence."""

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.claim_limits: list[int] = []
        self.writes: list[tuple[int, int]] = []
        self.reclaim_calls = 0
        self.bulk_marks: list[list[int]] = []
        self._lock = threading.Lock()

    def seed_pending(self, n: int, *, max_attempts: int = 3) -> None:
        for i in range(1, n + 1):
            self.rows[i] = {
                "id": i, "status": "PENDING", "attempt_count": 0, "max_attempts": max_attempts,
                "error_code": None, "error_summary": None, "rows_fetched": 0, "rows_written": 0,
                "started": False, "finished": False, "entity_id": f"{i:06d}.SZ", "dataset": "income_statements",
            }

    # --- unit_service primitive stand-ins ---
    def claim(self, *, group_key: str, limit: int, task_run_id: int | None = None) -> list[dict[str, Any]]:
        with self._lock:
            self.claim_limits.append(limit)
            picked = [
                r for r in sorted(self.rows.values(), key=lambda r: r["id"])
                if r["status"] in ("PENDING", "FAILED") and r["attempt_count"] < r["max_attempts"]
            ][:limit]
            for r in picked:
                r.update(status="RUNNING", attempt_count=r["attempt_count"] + 1, started=True, finished=False, error_code=None, error_summary=None)
            return [dict(r) for r in picked]

    def mark_ok(self, uid: int, *, rows_fetched: int = 0, rows_written: int = 0, metadata=None) -> None:
        with self._lock:
            self.rows[uid].update(status="OK", rows_fetched=rows_fetched, rows_written=rows_written, finished=True, error_code=None, error_summary=None)

    def mark_failed(self, uid: int, *, error_code: str = "UNIT_FAILED", error_summary: str = "", metadata=None) -> None:
        with self._lock:
            self.rows[uid].update(status="FAILED", finished=True, error_code=error_code, error_summary=error_summary)

    def mark_skipped(self, uid: int, *, reason: str = "skipped", metadata=None, rows_fetched: int = 0, rows_written: int = 0) -> None:
        with self._lock:
            self.rows[uid].update(status="SKIPPED", rows_fetched=rows_fetched, rows_written=rows_written, finished=True, error_code="SKIPPED", error_summary=reason)

    def release(self, unit_ids, *, reason: str = "released") -> int:
        with self._lock:
            n = 0
            for uid in unit_ids:
                r = self.rows.get(int(uid))
                if r and r["status"] == "RUNNING":
                    r.update(status="PENDING", error_code="RUNNING_RELEASED", error_summary=reason)
                    n += 1
            return n

    def reclaim(self, *, group_key: str, stale_minutes: int = 30) -> int:
        with self._lock:
            self.reclaim_calls += 1
            n = 0
            for r in self.rows.values():
                if r["status"] == "RUNNING" and r.get("stale"):
                    r.update(status="PENDING", stale=False)
                    n += 1
            return n

    def prepare(self, ids) -> dict[str, Any]:
        with self._lock:
            inserted = 0
            for i in ids:
                if int(i) not in self.rows:
                    self.rows[int(i)] = {
                        "id": int(i), "status": "PENDING", "attempt_count": 0, "max_attempts": 3,
                        "error_code": None, "error_summary": None, "rows_fetched": 0, "rows_written": 0,
                        "started": False, "finished": False, "entity_id": str(i), "dataset": "announcement",
                    }
                    inserted += 1
            return {"planned": len(list(ids)), "inserted": inserted}

    def mark_units_ok_bulk(self, unit_ids, *, rows_fetched: int = 1, rows_written: int = 1, metadata_by_unit_id=None) -> int:
        with self._lock:
            self.bulk_marks.append([int(u) for u in unit_ids])
            n = 0
            for uid in unit_ids:
                r = self.rows.get(int(uid))
                if r and r["status"] == "RUNNING":
                    r.update(status="OK", rows_fetched=rows_fetched, rows_written=rows_written, finished=True, error_code=None, error_summary=None)
                    n += 1
            return n

    def counts(self, group_key: str | None = None) -> dict[str, int]:
        with self._lock:
            c = {"PENDING": 0, "RUNNING": 0, "OK": 0, "FAILED": 0, "SKIPPED": 0}
            for r in self.rows.values():
                c[r["status"]] += 1
            return c

    def snapshot(self) -> dict[int, tuple]:
        with self._lock:
            return {uid: tuple(r.get(k) for k in _TRACKED) for uid, r in sorted(self.rows.items())}


def _make_run_one(fake: FakeUnits, fail_ids=(), skip_ids=()):
    """Self-marking run_one mirroring gap/market_validator: business → mark_unit_*; returns entry."""
    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        uid = int(unit["id"])
        if uid in fail_ids:
            entry = {"ok": False, "unit_id": uid, "dataset": unit.get("dataset"), "ts_code": unit.get("entity_id"), "error": "boom"}
            fake.mark_failed(uid, error_code="ValueError", error_summary="boom", metadata={"result": entry})
            return entry
        if uid in skip_ids:
            entry = {"ok": True, "unit_id": uid, "status": "skipped"}
            fake.mark_skipped(uid, reason="skip", metadata={"result": entry})
            return entry
        entry = {"ok": True, "unit_id": uid, "rows_fetched": 10, "rows_written": 8}
        fake.mark_ok(uid, rows_fetched=10, rows_written=8, metadata={"result": entry})
        with fake._lock:
            fake.writes.append((uid, 8))
        return entry
    return run_one


def _orig_gap_loop(fake, run_one, *, worker_count, total_limit=None, cancel_check=None, progress_emit=None):
    """Verbatim pre-refactor gap claim-into-pool loop, deps bound to the fake."""
    reclaimed = fake.reclaim(group_key="g", stale_minutes=60)
    processed_this_run = 0
    results: list[dict[str, Any]] = []
    cancelled = False

    def remaining_capacity():
        if total_limit is None:
            return worker_count * 2
        return max(total_limit - processed_this_run - len(futures), 0)

    if progress_emit:
        progress_emit("prepared")
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="fundamental-gap") as executor:
        futures: dict[Any, dict[str, Any]] = {}

        def fill_queue():
            if cancel_check and cancel_check():
                return
            needed = min(max(worker_count * 2 - len(futures), 0), remaining_capacity())
            if needed <= 0:
                return
            for unit in fake.claim(group_key="g", limit=needed):
                futures[executor.submit(run_one, unit)] = unit

        fill_queue()
        while futures:
            if cancel_check and cancel_check():
                cancelled = True
                break
            for future in as_completed(list(futures)):
                futures.pop(future, None)
                results.append(future.result())
                processed_this_run += 1
                break
            if progress_emit and (processed_this_run % max(worker_count, 8) == 0):
                progress_emit("running")
            if total_limit is not None and processed_this_run >= total_limit:
                break
            fill_queue()
    if progress_emit:
        progress_emit("finished")
    counts = fake.counts("g")
    return {"reclaimed": reclaimed, "processed_this_run": processed_this_run, "results": results, "counts": counts, "cancelled": cancelled}


def _run_new(monkeypatch, fake, run_one, *, worker_count, total_limit=None, cancel_check=None, progress_emit=None):
    monkeypatch.setattr(unit_runner, "claim_sync_units", lambda **kw: fake.claim(**kw))
    monkeypatch.setattr(unit_runner, "reclaim_stale_units", lambda **kw: fake.reclaim(**kw))
    monkeypatch.setattr(unit_runner, "unit_status_counts", lambda group_key=None: fake.counts(group_key))
    return run_unit_claim_loop(
        group_key="g", run_one=run_one, worker_count=worker_count,
        reclaim="initial", reclaim_stale_minutes=60, marking="per_unit", rounds="until_drained",
        capacity=worker_count * 2, total_limit=total_limit, cancel_check=cancel_check,
        progress_emit=progress_emit, progress_prepared="prepared", progress_running="running",
        progress_finished="finished", progress_every=max(worker_count, 8), thread_name_prefix="fundamental-gap",
    )


def test_serial_matches_original_row_by_row_and_claim_batching(monkeypatch):
    # worker_count=1 → single pool thread → deterministic: claim_limits, snapshot, outcome all comparable exactly.
    old_fake = FakeUnits(); old_fake.seed_pending(20)
    old_prog: list[str] = []
    old = _orig_gap_loop(old_fake, _make_run_one(old_fake), worker_count=1, progress_emit=old_prog.append)

    new_fake = FakeUnits(); new_fake.seed_pending(20)
    new_prog: list[str] = []
    new = _run_new(monkeypatch, new_fake, _make_run_one(new_fake), worker_count=1, progress_emit=new_prog.append)

    assert new_fake.snapshot() == old_fake.snapshot()              # ① state transitions row-by-row
    assert sorted(new_fake.writes) == sorted(old_fake.writes)      # ② target writes
    assert new.processed_this_run == old["processed_this_run"]      # ③ outcome
    assert new.counts == old["counts"] and new.reclaimed == old["reclaimed"] and new.cancelled == old["cancelled"]
    assert new.results == old["results"]
    assert new_fake.claim_limits == old_fake.claim_limits          # claim batching (性能铁律)
    assert new_prog == old_prog                                    # progress cadence/text


def test_parallel_reaches_same_terminal_state(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(40)
    _orig_gap_loop(old_fake, _make_run_one(old_fake), worker_count=4)
    new_fake = FakeUnits(); new_fake.seed_pending(40)
    new = _run_new(monkeypatch, new_fake, _make_run_one(new_fake), worker_count=4)
    # completion order nondeterministic in parallel → compare order-independent invariants
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.counts == {"PENDING": 0, "RUNNING": 0, "OK": 40, "FAILED": 0, "SKIPPED": 0}
    assert new.processed_this_run == 40


def test_total_limit_truncation_matches_original(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(30)
    old = _orig_gap_loop(old_fake, _make_run_one(old_fake), worker_count=1, total_limit=12)
    new_fake = FakeUnits(); new_fake.seed_pending(30)
    new = _run_new(monkeypatch, new_fake, _make_run_one(new_fake), worker_count=1, total_limit=12)
    assert new.processed_this_run == old["processed_this_run"] == 12
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new_fake.claim_limits == old_fake.claim_limits
    assert new.counts == old["counts"]


def test_retry_attempt_trajectory_matches_original(monkeypatch):
    # a permanently-failing unit is re-claimed until attempt_count == max_attempts, then stuck FAILED.
    old_fake = FakeUnits(); old_fake.seed_pending(3, max_attempts=3)
    _orig_gap_loop(old_fake, _make_run_one(old_fake, fail_ids={2}), worker_count=1)
    new_fake = FakeUnits(); new_fake.seed_pending(3, max_attempts=3)
    _run_new(monkeypatch, new_fake, _make_run_one(new_fake, fail_ids={2}), worker_count=1)
    assert new_fake.snapshot() == old_fake.snapshot()
    assert old_fake.rows[2]["status"] == "FAILED" and old_fake.rows[2]["attempt_count"] == 3
    assert new_fake.rows[2]["status"] == "FAILED" and new_fake.rows[2]["attempt_count"] == 3


def test_crash_resume_equivalent_to_single_run(monkeypatch):
    # cancel midway → leftover units → second run drains to the same terminal state a single run reaches.
    full = FakeUnits(); full.seed_pending(20)
    _run_new(monkeypatch, full, _make_run_one(full), worker_count=1)
    full_snap = full.snapshot()

    crash = FakeUnits(); crash.seed_pending(20)
    state = {"n": 0}
    run_one = _make_run_one(crash)

    def counting_run_one(unit):
        state["n"] += 1
        return run_one(unit)

    def cancel():
        return state["n"] >= 5

    _run_new(monkeypatch, crash, counting_run_one, worker_count=1, cancel_check=cancel)
    mid = crash.counts("g")
    assert mid["OK"] < 20 and (mid["PENDING"] > 0 or mid["RUNNING"] > 0)  # not finished, leftovers remain
    # leftover RUNNING are reclaimable; second run drains everything
    for r in crash.rows.values():
        if r["status"] == "RUNNING":
            r["stale"] = True
    _run_new(monkeypatch, crash, _make_run_one(crash), worker_count=1)
    assert crash.snapshot() == full_snap                          # ④ resume converges to single-run terminal
    assert crash.counts("g")["OK"] == 20


def test_unsupported_modes_raise():
    rn = lambda unit: {"ok": True}
    with pytest.raises(NotImplementedError):
        run_unit_claim_loop(group_key="g", run_one=rn, worker_count=1, marking="bulk")
    with pytest.raises(NotImplementedError):
        run_unit_claim_loop(group_key="g", run_one=rn, worker_count=1, rounds="replan")
    with pytest.raises(NotImplementedError):
        run_unit_claim_loop(group_key="g", run_one=rn, worker_count=1, reclaim="each_round")


# --------------------------------------------------------------------------- #
# P3d-1 fundamental_incremental: serial (claim limit=1, no pool) + parallel folds.
# --------------------------------------------------------------------------- #

def _orig_incremental_loop(fake, run_one, *, worker_count, cancel_check=None, progress_cb=None):
    """Verbatim pre-refactor run_fundamental_incremental_sync loop (both branches)."""
    results: list[dict[str, Any]] = []
    cancelled = False

    def _emit():
        if not progress_cb:
            return
        counts = fake.counts("g")
        processed = counts["OK"] + counts["FAILED"] + counts["SKIPPED"]
        progress_cb(processed, sum(counts.values()), "running")

    if worker_count <= 1:
        while True:
            if cancel_check and cancel_check():
                cancelled = True
                break
            claimed = fake.claim(group_key="g", limit=1)
            if not claimed:
                break
            results.extend([run_one(unit) for unit in claimed])
            _emit()
    else:
        progress_every = max(worker_count, 12)
        completed_since_progress = 0
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="x") as executor:
            futures: dict[Any, dict[str, Any]] = {}

            def fill_queue():
                if cancel_check and cancel_check():
                    return
                needed = max(worker_count * 2 - len(futures), 0)
                if needed <= 0:
                    return
                for unit in fake.claim(group_key="g", limit=needed):
                    futures[executor.submit(run_one, unit)] = unit

            fill_queue()
            while futures:
                if cancel_check and cancel_check():
                    cancelled = True
                    break
                for future in as_completed(list(futures)):
                    futures.pop(future, None)
                    results.append(future.result())
                    completed_since_progress += 1
                    break
                if progress_cb and completed_since_progress >= progress_every:
                    _emit()
                    completed_since_progress = 0
                fill_queue()
            _emit()
    return {"results": results, "counts": fake.counts("g"), "cancelled": cancelled}


def _run_new_incremental(monkeypatch, fake, run_one, *, worker_count, cancel_check=None, progress_cb=None):
    monkeypatch.setattr(unit_runner, "claim_sync_units", lambda **kw: fake.claim(**kw))
    monkeypatch.setattr(unit_runner, "reclaim_stale_units", lambda **kw: fake.reclaim(**kw))
    monkeypatch.setattr(unit_runner, "unit_status_counts", lambda group_key=None: fake.counts(group_key))

    def emit(stage):
        counts = fake.counts("g")
        processed = counts["OK"] + counts["FAILED"] + counts["SKIPPED"]
        progress_cb(processed, sum(counts.values()), stage)

    return run_unit_claim_loop(
        group_key="g", run_one=run_one, worker_count=worker_count, reclaim="none",
        marking="per_unit", rounds="until_drained", capacity=worker_count * 2, cancel_check=cancel_check,
        progress_emit=emit if progress_cb else None, progress_running="running", progress_finished="running",
        progress_every=max(worker_count, 12), serial_when_single=True, serial_claim_limit=1,
    )


def test_incremental_serial_matches_original_with_claim_limit_one(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(15)
    old_prog: list = []
    old = _orig_incremental_loop(old_fake, _make_run_one(old_fake), worker_count=1, progress_cb=lambda *a: old_prog.append(a))

    new_fake = FakeUnits(); new_fake.seed_pending(15)
    new_prog: list = []
    new = _run_new_incremental(monkeypatch, new_fake, _make_run_one(new_fake), worker_count=1, progress_cb=lambda *a: new_prog.append(a))

    assert new_fake.snapshot() == old_fake.snapshot()
    assert sorted(new_fake.writes) == sorted(old_fake.writes)
    assert new.results == old["results"] and new.counts == old["counts"] and new.cancelled == old["cancelled"]
    assert new_fake.claim_limits == old_fake.claim_limits        # serial claims limit=1 every iteration
    assert set(new_fake.claim_limits) == {1}
    assert new_prog == old_prog                                  # serial emits per iteration, exact


def test_incremental_parallel_reaches_same_terminal_state(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(40)
    _orig_incremental_loop(old_fake, _make_run_one(old_fake), worker_count=4)
    new_fake = FakeUnits(); new_fake.seed_pending(40)
    new = _run_new_incremental(monkeypatch, new_fake, _make_run_one(new_fake), worker_count=4)
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.counts == {"PENDING": 0, "RUNNING": 0, "OK": 40, "FAILED": 0, "SKIPPED": 0}


def test_incremental_serial_retry_trajectory_matches_original(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(3, max_attempts=3)
    _orig_incremental_loop(old_fake, _make_run_one(old_fake, fail_ids={2}), worker_count=1)
    new_fake = FakeUnits(); new_fake.seed_pending(3, max_attempts=3)
    _run_new_incremental(monkeypatch, new_fake, _make_run_one(new_fake, fail_ids={2}), worker_count=1)
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new_fake.rows[2]["status"] == "FAILED" and new_fake.rows[2]["attempt_count"] == 3


def test_incremental_serial_cancel_matches_original(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(20)
    st_old = {"n": 0}
    old_ro = _make_run_one(old_fake)
    _orig_incremental_loop(old_fake, lambda u: (st_old.__setitem__("n", st_old["n"] + 1), old_ro(u))[1], worker_count=1, cancel_check=lambda: st_old["n"] >= 5)

    new_fake = FakeUnits(); new_fake.seed_pending(20)
    st_new = {"n": 0}
    new_ro = _make_run_one(new_fake)
    new = _run_new_incremental(monkeypatch, new_fake, lambda u: (st_new.__setitem__("n", st_new["n"] + 1), new_ro(u))[1], worker_count=1, cancel_check=lambda: st_new["n"] >= 5)
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.cancelled is True


# --------------------------------------------------------------------------- #
# P3d-2 market_validator: batch-drain cadence (claim limit=worker_count → drain
# → re-claim) + mark_unit_skipped terminal (run_one self-marks, marking=per_unit).
# --------------------------------------------------------------------------- #

def _orig_market_validator_loop(fake, run_one, *, worker_count, cancel_check=None, progress_cb=None):
    """Verbatim pre-refactor validate_event_impacts loop."""
    details: list[dict[str, Any]] = []
    cancelled = False
    while True:
        if cancel_check is not None and cancel_check():
            cancelled = True
            break
        claimed = fake.claim(group_key="g", limit=worker_count)
        if not claimed:
            break
        if worker_count <= 1:
            batch_details = [run_one(unit) for unit in claimed]
        else:
            batch_details = []
            with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="x") as executor:
                futures = {executor.submit(run_one, unit): unit for unit in claimed}
                for future in as_completed(futures):
                    batch_details.append(future.result())
        details.extend(batch_details)
        if progress_cb is not None:
            counts = fake.counts("g")
            processed = counts["OK"] + counts["FAILED"] + counts["SKIPPED"]
            progress_cb(processed, sum(counts.values()), "running")
    return {"details": details, "counts": fake.counts("g"), "cancelled": cancelled}


def _run_new_market_validator(monkeypatch, fake, run_one, *, worker_count, cancel_check=None, progress_cb=None):
    monkeypatch.setattr(unit_runner, "claim_sync_units", lambda **kw: fake.claim(**kw))
    monkeypatch.setattr(unit_runner, "reclaim_stale_units", lambda **kw: fake.reclaim(**kw))
    monkeypatch.setattr(unit_runner, "unit_status_counts", lambda group_key=None: fake.counts(group_key))

    def emit(stage):
        counts = fake.counts("g")
        processed = counts["OK"] + counts["FAILED"] + counts["SKIPPED"]
        progress_cb(processed, sum(counts.values()), stage)

    return run_unit_claim_loop(
        group_key="g", run_one=run_one, worker_count=worker_count, reclaim="none",
        marking="per_unit", rounds="batch_drain", batch_claim_limit=worker_count, cancel_check=cancel_check,
        progress_emit=emit if progress_cb else None, progress_running="running", thread_name_prefix="x",
    )


def test_market_validator_serial_matches_with_claim_limit_worker_count(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(15)
    old_prog: list = []
    old = _orig_market_validator_loop(old_fake, _make_run_one(old_fake, skip_ids={3, 7}), worker_count=1, progress_cb=lambda *a: old_prog.append(a))
    new_fake = FakeUnits(); new_fake.seed_pending(15)
    new_prog: list = []
    new = _run_new_market_validator(monkeypatch, new_fake, _make_run_one(new_fake, skip_ids={3, 7}), worker_count=1, progress_cb=lambda *a: new_prog.append(a))

    assert new_fake.snapshot() == old_fake.snapshot()            # incl. SKIPPED terminal rows
    assert sorted(new.results, key=lambda r: r["unit_id"]) == sorted(old["details"], key=lambda r: r["unit_id"])
    assert new.counts == old["counts"] and new.counts["SKIPPED"] == 2
    assert new_fake.claim_limits == old_fake.claim_limits and set(new_fake.claim_limits) == {1}  # limit=worker_count
    assert new_prog == old_prog


def test_market_validator_parallel_terminal_and_claim_batching(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(40)
    _orig_market_validator_loop(old_fake, _make_run_one(old_fake, skip_ids={5, 15, 25}), worker_count=4)
    new_fake = FakeUnits(); new_fake.seed_pending(40)
    new = _run_new_market_validator(monkeypatch, new_fake, _make_run_one(new_fake, skip_ids={5, 15, 25}), worker_count=4)
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.counts == {"PENDING": 0, "RUNNING": 0, "OK": 37, "FAILED": 0, "SKIPPED": 3}
    assert set(new_fake.claim_limits) == {4}                     # every round claims limit=worker_count
    assert new_fake.claim_limits == old_fake.claim_limits


def test_market_validator_retry_and_cancel_match_original(monkeypatch):
    # retry: failing unit re-claimed to max_attempts
    old_fake = FakeUnits(); old_fake.seed_pending(3, max_attempts=3)
    _orig_market_validator_loop(old_fake, _make_run_one(old_fake, fail_ids={2}), worker_count=1)
    new_fake = FakeUnits(); new_fake.seed_pending(3, max_attempts=3)
    _run_new_market_validator(monkeypatch, new_fake, _make_run_one(new_fake, fail_ids={2}), worker_count=1)
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new_fake.rows[2]["status"] == "FAILED" and new_fake.rows[2]["attempt_count"] == 3

    # cancel: top-of-round stop, identical residual
    old2 = FakeUnits(); old2.seed_pending(20); st_o = {"n": 0}; ro_o = _make_run_one(old2)
    _orig_market_validator_loop(old2, lambda u: (st_o.__setitem__("n", st_o["n"] + 1), ro_o(u))[1], worker_count=1, cancel_check=lambda: st_o["n"] >= 4)
    new2 = FakeUnits(); new2.seed_pending(20); st_n = {"n": 0}; ro_n = _make_run_one(new2)
    out = _run_new_market_validator(monkeypatch, new2, lambda u: (st_n.__setitem__("n", st_n["n"] + 1), ro_n(u))[1], worker_count=1, cancel_check=lambda: st_n["n"] >= 4)
    assert new2.snapshot() == old2.snapshot() and out.cancelled is True


# --------------------------------------------------------------------------- #
# P3d-3 news_providers: batch-drain with a BIG claim batch, mid-batch cancel
# (batch_cancel) + release-unprocessed/progress post-processing (on_batch_done),
# and run_one that can add child units mid-run (cninfo adaptive split).
# --------------------------------------------------------------------------- #

def _news_release(fake, claimed, batch_results):
    processed_ids = {int(item["unit_id"]) for item in batch_results if item.get("unit_id") is not None}
    claimed_ids = {int(item["id"]) for item in claimed if item.get("id") is not None}
    unprocessed_ids = sorted(claimed_ids - processed_ids)
    if unprocessed_ids:
        fake.release(unprocessed_ids, reason="news provider batch released after cancellation")


def _orig_news_loop(fake, run_one, *, worker_count, claim_batch_size, cancel_check=None):
    """Verbatim pre-refactor backfill_news_providers loop (batch via run_parallel_pool == _run_task_parallel)."""
    results: list[dict[str, Any]] = []
    while True:
        if cancel_check and cancel_check():
            break
        claimed = fake.claim(group_key="g", limit=claim_batch_size)
        if not claimed:
            break
        batch_results = run_parallel_pool(
            claimed, run_one, worker_count=worker_count, result_order="completion",
            cancel_check=cancel_check, progress_stage="news provider",
        )
        results.extend(batch_results)
        _news_release(fake, claimed, batch_results)
    return {"results": results, "counts": fake.counts("g")}


def _run_new_news(monkeypatch, fake, run_one, *, worker_count, claim_batch_size, cancel_check=None):
    monkeypatch.setattr(unit_runner, "claim_sync_units", lambda **kw: fake.claim(**kw))
    monkeypatch.setattr(unit_runner, "reclaim_stale_units", lambda **kw: fake.reclaim(**kw))
    monkeypatch.setattr(unit_runner, "unit_status_counts", lambda group_key=None: fake.counts(group_key))
    return run_unit_claim_loop(
        group_key="g", run_one=run_one, worker_count=worker_count, reclaim="none", marking="per_unit",
        rounds="batch_drain", batch_claim_limit=claim_batch_size, batch_cancel=True,
        on_batch_done=lambda claimed, batch: _news_release(fake, claimed, batch),
        cancel_check=cancel_check, thread_name_prefix="news provider",
    )


def test_news_drain_matches_original_with_big_claim_batch(monkeypatch):
    old_fake = FakeUnits(); old_fake.seed_pending(50)
    old = _orig_news_loop(old_fake, _make_run_one(old_fake), worker_count=4, claim_batch_size=20)
    new_fake = FakeUnits(); new_fake.seed_pending(50)
    new = _run_new_news(monkeypatch, new_fake, _make_run_one(new_fake), worker_count=4, claim_batch_size=20)
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.counts == old["counts"] == {"PENDING": 0, "RUNNING": 0, "OK": 50, "FAILED": 0, "SKIPPED": 0}
    assert new_fake.claim_limits == old_fake.claim_limits and set(new_fake.claim_limits) == {20}  # big batch limit


def test_news_mid_batch_cancel_releases_unprocessed_matches_original(monkeypatch):
    # worker_count=1 → run_parallel_pool serial → deterministic which units complete before cancel.
    old_fake = FakeUnits(); old_fake.seed_pending(20)
    st_o = {"n": 0}; ro_o = _make_run_one(old_fake)
    _orig_news_loop(old_fake, lambda u: (st_o.__setitem__("n", st_o["n"] + 1), ro_o(u))[1], worker_count=1, claim_batch_size=20, cancel_check=lambda: st_o["n"] >= 6)

    new_fake = FakeUnits(); new_fake.seed_pending(20)
    st_n = {"n": 0}; ro_n = _make_run_one(new_fake)
    _run_new_news(monkeypatch, new_fake, lambda u: (st_n.__setitem__("n", st_n["n"] + 1), ro_n(u))[1], worker_count=1, claim_batch_size=20, cancel_check=lambda: st_n["n"] >= 6)

    assert new_fake.snapshot() == old_fake.snapshot()
    mid = new_fake.counts("g")
    # some completed OK, the rest released back to PENDING (not stuck RUNNING)
    assert mid["RUNNING"] == 0 and mid["OK"] > 0 and mid["PENDING"] > 0


def test_news_run_one_adding_child_units_drains_in_later_rounds(monkeypatch):
    # simulate cninfo adaptive split: unit 1 seeds a child unit (id 101) + marks itself skipped.
    def make_split_run_one(fake):
        base = _make_run_one(fake)
        def run_one(unit):
            uid = int(unit["id"])
            if uid == 1:
                with fake._lock:
                    fake.rows[101] = {
                        "id": 101, "status": "PENDING", "attempt_count": 0, "max_attempts": 3,
                        "error_code": None, "error_summary": None, "rows_fetched": 0, "rows_written": 0,
                        "started": False, "finished": False, "entity_id": "child", "dataset": "news_articles",
                    }
                entry = {"unit_id": uid, "ok": True, "split_units_added": 1}
                fake.mark_skipped(uid, reason="split_due_to_cninfo_page_cap", metadata={"result": entry})
                return entry
            return base(unit)
        return run_one

    new_fake = FakeUnits(); new_fake.seed_pending(5)
    new = _run_new_news(monkeypatch, new_fake, make_split_run_one(new_fake), worker_count=1, claim_batch_size=20)
    # child unit 101 was added mid-run and drained to OK in a later round; parent 1 is SKIPPED
    assert new_fake.rows[101]["status"] == "OK"
    assert new_fake.rows[1]["status"] == "SKIPPED"
    assert new.counts["OK"] == 5 and new.counts["SKIPPED"] == 1


# --------------------------------------------------------------------------- #
# P3f-1 announcement_parser: the replan cadence — a re-fetch/prepare outer round
# wrapping an inner claim-drain, each-round reclaim, bulk mark (mark_units_ok_bulk).
# --------------------------------------------------------------------------- #

class _Candidates:
    """Forward-paginated candidate source (≙ list_unparsed_announcement_news_pg)."""

    def __init__(self, ids):
        self.rows = [{"id": i, "postgres_news_id": i} for i in ids]

    def fetch(self, after_news_id, limit):
        avail = [r for r in self.rows if after_news_id is None or r["id"] > after_news_id]
        return avail[:limit]


def _orig_announcement_loop(fake, candidates, *, batch_limit, claim_limit, max_rounds, run_until_empty, cancel_check=None):
    """Verbatim pre-refactor backfill_announcement_insights 2-layer loop (bulk path)."""
    results: list[dict[str, Any]] = []
    cancelled = False
    rounds = 0
    after_news_id = None
    while True:
        if cancel_check is not None and cancel_check():
            cancelled = True
            break
        if rounds >= max_rounds:
            break
        rows = candidates.fetch(after_news_id, batch_limit)
        if not rows:
            break
        after_news_id = max(r["id"] for r in rows)
        rounds += 1
        prepared = fake.prepare([r["id"] for r in rows])
        fake.reclaim(group_key="g", stale_minutes=60)
        claimed_this_round = 0
        while True:
            if cancel_check is not None and cancel_check():
                cancelled = True
                break
            claimed = fake.claim(group_key="g", limit=claim_limit)
            if not claimed:
                break
            claimed_this_round += len(claimed)
            ok_ids = [int(u["id"]) for u in claimed]
            fake.mark_units_ok_bulk(ok_ids)
            results.extend([{"unit_id": uid, "ok": True} for uid in ok_ids])
        if claimed_this_round == 0 and int(prepared.get("inserted") or 0) == 0:
            break
        if cancelled:
            break
        if not run_until_empty:
            break
    return {"rounds": rounds, "results": results, "counts": fake.counts("g"), "reclaim_calls": fake.reclaim_calls, "cancelled": cancelled}


def _run_new_replan(monkeypatch, fake, candidates, *, batch_limit, claim_limit, max_rounds, run_until_empty, cancel_check=None):
    monkeypatch.setattr(unit_runner, "claim_sync_units", lambda **kw: fake.claim(**kw))
    monkeypatch.setattr(unit_runner, "reclaim_stale_units", lambda **kw: fake.reclaim(**kw))
    monkeypatch.setattr(unit_runner, "unit_status_counts", lambda group_key=None: fake.counts(group_key))
    cursor = {"after": None}

    def plan_round():
        rows = candidates.fetch(cursor["after"], batch_limit)
        if not rows:
            return {"has_rows": False}
        cursor["after"] = max(r["id"] for r in rows)
        prepared = fake.prepare([r["id"] for r in rows])
        return {"has_rows": True, "inserted": int(prepared.get("inserted") or 0)}

    def process_batch(claimed):
        ok_ids = [int(u["id"]) for u in claimed]
        fake.mark_units_ok_bulk(ok_ids)
        return [{"unit_id": uid, "ok": True} for uid in ok_ids]

    return run_unit_replan_loop(
        group_key="g", plan_round=plan_round, process_batch=process_batch, claim_limit=claim_limit,
        max_rounds=max_rounds, run_until_empty=run_until_empty, reclaim="each_round", cancel_check=cancel_check,
    )


def test_announcement_multiround_replan_matches_original(monkeypatch):
    old_fake = FakeUnits()
    old = _orig_announcement_loop(old_fake, _Candidates(range(1, 31)), batch_limit=10, claim_limit=4, max_rounds=200, run_until_empty=True)
    new_fake = FakeUnits()
    new = _run_new_replan(monkeypatch, new_fake, _Candidates(range(1, 31)), batch_limit=10, claim_limit=4, max_rounds=200, run_until_empty=True)

    assert new.rounds == old["rounds"] == 3                       # 30 candidates / batch_limit 10
    assert new_fake.snapshot() == old_fake.snapshot()             # all 30 OK
    assert new.counts == old["counts"] == {"PENDING": 0, "RUNNING": 0, "OK": 30, "FAILED": 0, "SKIPPED": 0}
    assert new.results == old["results"]
    assert new_fake.reclaim_calls == old_fake.reclaim_calls == 3  # reclaim each round
    assert new_fake.claim_limits == old_fake.claim_limits and set(new_fake.claim_limits) == {4}
    assert new_fake.bulk_marks == old_fake.bulk_marks             # same batches bulk-marked OK


def test_announcement_single_round_when_not_run_until_empty(monkeypatch):
    old_fake = FakeUnits()
    old = _orig_announcement_loop(old_fake, _Candidates(range(1, 31)), batch_limit=10, claim_limit=4, max_rounds=1, run_until_empty=False)
    new_fake = FakeUnits()
    new = _run_new_replan(monkeypatch, new_fake, _Candidates(range(1, 31)), batch_limit=10, claim_limit=4, max_rounds=1, run_until_empty=False)
    assert new.rounds == old["rounds"] == 1                       # one round only
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.counts["OK"] == old["counts"]["OK"] == 10          # only the first batch_limit drained
    assert new_fake.reclaim_calls == old_fake.reclaim_calls == 1


def test_announcement_cancel_matches_original(monkeypatch):
    st_o = {"n": 0}
    old_fake = FakeUnits()
    _orig_announcement_loop(old_fake, _Candidates(range(1, 31)), batch_limit=10, claim_limit=4, max_rounds=200, run_until_empty=True, cancel_check=lambda: (st_o.__setitem__("n", st_o["n"] + 1), st_o["n"] >= 4)[1])
    st_n = {"n": 0}
    new_fake = FakeUnits()
    out = _run_new_replan(monkeypatch, new_fake, _Candidates(range(1, 31)), batch_limit=10, claim_limit=4, max_rounds=200, run_until_empty=True, cancel_check=lambda: (st_n.__setitem__("n", st_n["n"] + 1), st_n["n"] >= 4)[1])
    assert new_fake.snapshot() == old_fake.snapshot()
    assert out.cancelled is True


# --------------------------------------------------------------------------- #
# P3f-2 event_extractor: same replan skeleton but reclaim=initial, the final empty
# fetch counts as a round, and cancel releases the just-claimed batch (early-return).
# --------------------------------------------------------------------------- #

def _orig_event_loop(fake, candidates, *, round_limit, claim_limit, max_rounds, run_until_empty, cancel_check=None):
    """Verbatim pre-refactor backfill_event_extraction_history loop (bulk path)."""
    fake.reclaim(group_key="g", stale_minutes=30)  # initial reclaim, once
    total_checked = 0
    rounds = 0
    after_news_id = None

    def cancelled():
        return bool(cancel_check and cancel_check())

    def _result(c):
        return {"rounds": rounds, "checked": total_checked, "cancelled": c, "reclaim_calls": fake.reclaim_calls, "counts": fake.counts("g")}

    while rounds < max(int(max_rounds), 1):
        if cancelled():
            return _result(True)
        rounds += 1
        cand = candidates.fetch(after_news_id, round_limit)
        if cand:
            after_news_id = max(r["id"] for r in cand)
        fake.prepare([r["id"] for r in cand])
        while True:
            if cancelled():
                return _result(True)
            claimed = fake.claim(group_key="g", limit=claim_limit)
            if not claimed:
                break
            if cancelled():
                fake.release([int(u["id"]) for u in claimed])
                return _result(True)
            fake.mark_units_ok_bulk([int(u["id"]) for u in claimed])
            total_checked += len(claimed)
        if not cand or not run_until_empty:
            break
    return _result(False)


def _run_new_event_replan(monkeypatch, fake, candidates, *, round_limit, claim_limit, max_rounds, run_until_empty, cancel_check=None):
    monkeypatch.setattr(unit_runner, "claim_sync_units", lambda **kw: fake.claim(**kw))
    monkeypatch.setattr(unit_runner, "reclaim_stale_units", lambda **kw: fake.reclaim(**kw))
    monkeypatch.setattr(unit_runner, "unit_status_counts", lambda group_key=None: fake.counts(group_key))
    cursor = {"after": None}

    def plan_round():
        cand = candidates.fetch(cursor["after"], round_limit)
        if cand:
            cursor["after"] = max(r["id"] for r in cand)
        fake.prepare([r["id"] for r in cand])
        return {"has_rows": True, "has_candidates": bool(cand)}

    def process_batch(claimed):
        fake.mark_units_ok_bulk([int(u["id"]) for u in claimed])
        return [{"unit_id": int(u["id"]), "checked": 1} for u in claimed]

    return run_unit_replan_loop(
        group_key="g", plan_round=plan_round, process_batch=process_batch, claim_limit=claim_limit,
        max_rounds=max(int(max_rounds), 1), run_until_empty=run_until_empty, reclaim="initial",
        reclaim_stale_minutes=30, cancel_check=cancel_check,
        should_continue=lambda plan, claimed_this_round: bool(plan.get("has_candidates")) and run_until_empty,
        release_claimed=lambda claimed: fake.release([int(u["id"]) for u in claimed]),
    )


def test_event_multiround_counts_empty_round_and_reclaims_once(monkeypatch):
    old_fake = FakeUnits()
    old = _orig_event_loop(old_fake, _Candidates(range(1, 31)), round_limit=10, claim_limit=4, max_rounds=200, run_until_empty=True)
    new_fake = FakeUnits()
    new = _run_new_event_replan(monkeypatch, new_fake, _Candidates(range(1, 31)), round_limit=10, claim_limit=4, max_rounds=200, run_until_empty=True)

    assert new.rounds == old["rounds"] == 4                       # 3 non-empty + 1 empty fetch round
    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.counts == old["counts"] == {"PENDING": 0, "RUNNING": 0, "OK": 30, "FAILED": 0, "SKIPPED": 0}
    assert new_fake.reclaim_calls == old_fake.reclaim_calls == 1  # initial reclaim only, NOT per round
    assert new_fake.bulk_marks == old_fake.bulk_marks


def test_event_cancel_after_claim_releases_batch_matches_original(monkeypatch):
    # cancel fires after a claim → the just-claimed batch is released back to PENDING (not stuck RUNNING).
    st_o = {"n": 0}
    old_fake = FakeUnits()
    old = _orig_event_loop(old_fake, _Candidates(range(1, 21)), round_limit=20, claim_limit=4, max_rounds=200, run_until_empty=True, cancel_check=lambda: (st_o.__setitem__("n", st_o["n"] + 1), st_o["n"] >= 3)[1])
    st_n = {"n": 0}
    new_fake = FakeUnits()
    new = _run_new_event_replan(monkeypatch, new_fake, _Candidates(range(1, 21)), round_limit=20, claim_limit=4, max_rounds=200, run_until_empty=True, cancel_check=lambda: (st_n.__setitem__("n", st_n["n"] + 1), st_n["n"] >= 3)[1])

    assert new_fake.snapshot() == old_fake.snapshot()
    assert new.cancelled is True and old["cancelled"] is True
    assert new_fake.counts("g")["RUNNING"] == 0                   # released, nothing stuck RUNNING
    assert new_fake.reclaim_calls == old_fake.reclaim_calls == 1
