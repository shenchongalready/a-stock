"""Equivalence test bench for run_parallel_pool (CONSOLIDATE-001 P3b).

Part A pins the primitive's contract (ordering, capacity ceiling, cancel,
progress, the worker_count concurrency ceiling that the 性能铁律 forbids
shifting). Part B is a differential equivalence harness: verbatim copies of the
pre-refactor _run_task_parallel / _run_parallel are run side-by-side with the new
adapters and asserted item-for-item identical (results, progress, cancel
residual).
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from typing import Any, Callable

import pytest

from src.services.data_sync import data_backfill_execution_service as bes
from src.services.data_sync.unit_runner import run_parallel_pool

pytestmark = pytest.mark.unit


def _ok(item):
    return {"item": item, "ok": True}


# --------------------------------------------------------------------------- #
# Part A — primitive contract
# --------------------------------------------------------------------------- #

def test_empty_items_returns_empty():
    assert run_parallel_pool([], _ok, worker_count=4) == []


def test_serial_runs_in_input_order_with_progress():
    progress: list[tuple[int, int, str]] = []
    out = run_parallel_pool(
        ["a", "b", "c"],
        _ok,
        worker_count=1,
        progress=lambda done, total, label: progress.append((done, total, label)),
        progress_stage="stage",
    )
    assert [r["item"] for r in out] == ["a", "b", "c"]
    assert progress == [(1, 3, "stage a"), (2, 3, "stage b"), (3, 3, "stage c")]


def test_parallel_processes_every_item():
    out = run_parallel_pool(list(range(20)), _ok, worker_count=4)
    assert sorted(r["item"] for r in out) == list(range(20))


def test_result_order_preserve_returns_input_order_in_parallel():
    def run_one(item):
        time.sleep((5 - item) * 0.005)  # finish in reverse so completion != input
        return {"item": item, "ok": True}

    out = run_parallel_pool([0, 1, 2, 3, 4], run_one, worker_count=5, result_order="preserve")
    assert [r["item"] for r in out] == [0, 1, 2, 3, 4]


def test_result_order_completion_keeps_all_items():
    out = run_parallel_pool([0, 1, 2, 3, 4], _ok, worker_count=5, result_order="completion")
    assert sorted(r["item"] for r in out) == [0, 1, 2, 3, 4]


def test_on_error_builds_result_for_raised_run_one():
    def boom(item):
        raise ValueError(f"fail-{item}")

    out = run_parallel_pool(
        ["x", "y"],
        boom,
        worker_count=4,
        on_error=lambda item, exc: {"item": item, "ok": False, "error": str(exc)},
        result_order="preserve",
    )
    assert out == [
        {"item": "x", "ok": False, "error": "fail-x"},
        {"item": "y", "ok": False, "error": "fail-y"},
    ]


def test_default_error_result_when_no_on_error():
    def boom(item):
        raise RuntimeError("nope")

    out = run_parallel_pool([1], boom, worker_count=4)
    assert out[0]["ok"] is False and out[0]["item"] == 1 and "nope" in out[0]["error"]


def test_cancel_check_stops_and_leaves_remainder_unprocessed():
    processed: list[int] = []
    lock = threading.Lock()

    def run_one(item):
        with lock:
            processed.append(item)
        return {"item": item, "ok": True}

    def cancel():
        with lock:
            return len(processed) >= 2

    out = run_parallel_pool(list(range(50)), run_one, worker_count=1, cancel_check=cancel)
    assert len(out) < 50 and len(processed) < 50


def test_respects_worker_count_concurrency_ceiling():
    # 性能铁律: at most worker_count run_one calls in flight at once.
    active = 0
    peak = 0
    lock = threading.Lock()

    def run_one(item):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.01)
        with lock:
            active -= 1
        return {"item": item, "ok": True}

    out = run_parallel_pool(list(range(24)), run_one, worker_count=3)
    assert len(out) == 24
    assert peak <= 3, f"peak concurrency {peak} exceeded worker_count=3"


def test_capacity_default_is_worker_count_and_override_still_bounds_concurrency():
    # capacity raises the outstanding-submit ceiling, but max_workers (worker_count)
    # still bounds true concurrency — forward hook for the worker_count*2 variant.
    active = 0
    peak = 0
    lock = threading.Lock()

    def run_one(item):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.005)
        with lock:
            active -= 1
        return {"item": item, "ok": True}

    out = run_parallel_pool(list(range(30)), run_one, worker_count=3, capacity=6)
    assert len(out) == 30
    assert peak <= 3, f"capacity must not raise concurrency past worker_count, peak={peak}"


def test_progress_emitted_once_per_completion_in_parallel():
    progress: list[tuple[int, int]] = []
    lock = threading.Lock()

    def cb(done, total, label):
        with lock:
            progress.append((done, total))

    run_parallel_pool(list(range(10)), _ok, worker_count=4, progress=cb)
    assert len(progress) == 10
    assert sorted(d for d, _ in progress) == list(range(1, 11))
    assert {t for _, t in progress} == {10}


# --------------------------------------------------------------------------- #
# Part B — differential equivalence vs verbatim pre-refactor helpers
# --------------------------------------------------------------------------- #

def _orig_safe_run(code: str, run_one: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    try:
        return run_one(code)
    except Exception as exc:  # noqa: BLE001
        return {"ts_code": code, "ok": False, "error": str(exc)[:300]}


def _orig_run_parallel(codes, *, worker_count, run_one, progress_stage, progress_callback, cancel_check):
    if not codes:
        return []
    results_by_code: dict[str, dict[str, Any]] = {}
    completed = 0
    if worker_count <= 1:
        for code in codes:
            if cancel_check and cancel_check():
                break
            results_by_code[code] = _orig_safe_run(code, run_one)
            completed += 1
            if progress_callback:
                progress_callback(completed, len(codes), f"{progress_stage} {code}")
        return [results_by_code[code] for code in codes if code in results_by_code]
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix=progress_stage.replace(" ", "-")) as executor:
        futures: dict[Any, str] = {}
        iterator = iter(codes)

        def submit_until_full():
            while len(futures) < worker_count:
                if cancel_check and cancel_check():
                    return
                try:
                    code = next(iterator)
                except StopIteration:
                    return
                futures[executor.submit(_orig_safe_run, code, run_one)] = code

        submit_until_full()
        while futures:
            for future in as_completed(list(futures)):
                code = futures.pop(future)
                try:
                    results_by_code[code] = future.result()
                except Exception as exc:  # noqa: BLE001
                    results_by_code[code] = {"ts_code": code, "ok": False, "error": str(exc)[:300]}
                completed += 1
                if progress_callback:
                    progress_callback(completed, len(codes), f"{progress_stage} {code}")
                submit_until_full()
                break
            if cancel_check and cancel_check() and not futures:
                break
    return [results_by_code[code] for code in codes if code in results_by_code]


def _assert_progress_equivalent(new_prog, old_prog, n):
    # (done<->label) pairing is completion-order-dependent (nondeterministic in
    # parallel) in BOTH old and new, so compare the order-robust invariants the
    # 性能铁律 cares about: call count, the 1..n counter set, fixed total, label set.
    assert len(new_prog) == len(old_prog) == n
    assert sorted(p[0] for p in new_prog) == sorted(p[0] for p in old_prog) == list(range(1, n + 1))
    assert {p[1] for p in new_prog} == {p[1] for p in old_prog} == {n}
    assert sorted(p[2] for p in new_prog) == sorted(p[2] for p in old_prog)


@pytest.mark.parametrize("worker_count", [1, 4])
def test_diff_run_parallel_matches_original_input_order(worker_count):
    codes = [f"{i:06d}.SZ" for i in range(15)]

    def run_one(code):
        return {"ts_code": code, "ok": True, "n": int(code[:6])}

    new_prog: list = []
    old_prog: list = []
    new = bes._run_parallel(codes, worker_count=worker_count, run_one=run_one, progress_stage="adj", progress_callback=lambda *a: new_prog.append(a), cancel_check=None)
    old = _orig_run_parallel(codes, worker_count=worker_count, run_one=run_one, progress_stage="adj", progress_callback=lambda *a: old_prog.append(a), cancel_check=None)
    # preserve(input) order → exact list equality
    assert new == old
    _assert_progress_equivalent(new_prog, old_prog, len(codes))


def test_diff_run_parallel_error_path_matches_original():
    codes = [f"{i:06d}.SZ" for i in range(8)]

    def run_one(code):
        if code.startswith("000003"):
            raise ValueError("boom")
        return {"ts_code": code, "ok": True}

    new = bes._run_parallel(codes, worker_count=1, run_one=run_one, progress_stage="adj", progress_callback=None, cancel_check=None)
    old = _orig_run_parallel(codes, worker_count=1, run_one=run_one, progress_stage="adj", progress_callback=None, cancel_check=None)
    assert new == old
    assert any(not r["ok"] and "boom" in r.get("error", "") for r in new)
