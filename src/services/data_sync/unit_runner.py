"""Execution orchestration primitives over the data_sync unit state machine
(CONSOLIDATE-001 P3).

This module is the orchestration layer that sits *above* the
``data_sync_unit_service`` DAL primitives (claim/mark/reclaim on
``data_sync_units``). P3b lands the first primitive — ``run_parallel_pool`` —
the single, behaviour-preserving extraction of the submit-until-full
ThreadPoolExecutor template that was copy-pasted across the executors.

P3b scope: only the two home helpers in ``data_backfill_execution_service``
(``_run_task_parallel`` / ``_run_parallel``) are migrated here. The other inline
copies (the ``capacity``-driven fill_queue in fundamental_gap /
fundamental_incremental, the submit-all pool in data_history) fold in during
their own P3c/d cutover, where one equivalence proof covers pool + claim
together.

性能铁律: this primitive reproduces the exact concurrency mechanics of the two
home helpers — ``worker_count`` max_workers, the in-flight submit ceiling
(``capacity`` or ``worker_count``), the submit-until-full refill, the
``as_completed`` single-pop / resubmit cadence, the ``cancel_check`` positions,
and per-completion progress emission. The real per-caller differences (item type
dict vs str, the ``_safe_run`` wrapper, the error-result shape, result ordering,
the capacity ceiling) are passed in as parameters, NOT flattened.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
from typing import Any, Callable, NamedTuple

from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    reclaim_stale_units,
    unit_status_counts,
)

ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def run_parallel_pool(
    items: list[Any],
    run_one: Callable[[Any], dict[str, Any]],
    *,
    worker_count: int,
    cancel_check: CancelCheck | None = None,
    progress: ProgressCallback | None = None,
    progress_stage: str = "",
    progress_label: Callable[[Any], str] | None = None,
    on_error: Callable[[Any, Exception], dict[str, Any]] | None = None,
    capacity: int | None = None,
    result_order: str = "preserve",
    checkpoint: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Run ``run_one`` over ``items`` with a bounded worker pool.

    Parameters cover the real differences between the two home helpers without
    flattening them:

    - ``worker_count``: pool ``max_workers`` (concurrency degree). ``<= 1`` →
      serial pass in input order, ``run_one`` invoked directly (the caller owns
      per-item exception handling, exactly as the originals — the stateless path
      passes a ``_safe_run``-wrapped callable, the unit path's ``run_one``
      self-catches).
    - ``capacity``: outstanding-futures submit ceiling for the refill loop;
      defaults to ``worker_count`` (the two home helpers' ``while len(futures) <
      worker_count``). A higher value submits ahead while ``max_workers`` still
      bounds concurrency — the forward hook for the ``worker_count * 2``
      fill_queue variant absorbed in P3c.
    - ``progress`` / ``progress_stage`` / ``progress_label``: per-completion
      progress callback; ``progress_label(item)`` builds the label string
      (defaults to ``f"{progress_stage} {item}"``) — covers
      ``_task_progress_label`` vs ``f"{stage} {code}"``.
    - ``on_error(item, exc)``: builds the result dict when a future raises
      (parallel branch only — the serial branch matches the originals by letting
      a raw ``run_one`` propagate). Covers the two error-result shapes.
    - ``result_order``: ``"preserve"`` returns input order keyed by item
      (last-write-wins, mirroring the stateless helper's ``results_by_code``);
      ``"completion"`` returns completion order (mirroring the unit helper's
      append order).
    """
    if not items:
        return []

    pairs: list[tuple[Any, dict[str, Any]]] = []

    if worker_count <= 1:
        completed = 0
        for item in items:
            if checkpoint is not None:
                checkpoint(f"{progress_stage}.before_item")
            if cancel_check and cancel_check():
                break
            result = run_one(item)
            pairs.append((item, result))
            completed += 1
            if progress:
                progress(completed, len(items), _label(progress_stage, progress_label, item))
            if checkpoint is not None:
                checkpoint(f"{progress_stage}.after_item")
        return _collect(pairs, items, result_order)

    submit_ceiling = capacity if capacity is not None else worker_count
    completed = 0
    executor = ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix=progress_stage.replace(" ", "-"))
    futures: dict[Any, Any] = {}
    try:
        iterator = iter(items)

        def submit_until_full() -> None:
            while len(futures) < submit_ceiling:
                if checkpoint is not None:
                    checkpoint(f"{progress_stage}.before_submit")
                if cancel_check and cancel_check():
                    return
                try:
                    item = next(iterator)
                except StopIteration:
                    return
                context = copy_context()
                futures[executor.submit(context.run, run_one, item)] = item

        submit_until_full()
        while futures:
            for future in as_completed(list(futures)):
                item = futures.pop(future)
                try:
                    pairs.append((item, future.result()))
                except TaskExecutionHalt:
                    raise
                except Exception as exc:  # noqa: BLE001 - mirror the originals' per-item error capture
                    pairs.append((item, _error_result(item, exc, on_error)))
                completed += 1
                if progress:
                    progress(completed, len(items), _label(progress_stage, progress_label, item))
                submit_until_full()
                break
            if cancel_check and cancel_check() and not futures:
                break
    except TaskExecutionHalt:
        _cancel_and_drain(futures)
        raise
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    return _collect(pairs, items, result_order)


def _cancel_and_drain(futures: dict[Any, Any]) -> None:
    """Cancel pending work and wait until every already-running context exits."""
    pending = list(futures)
    for future in pending:
        future.cancel()
    for future in pending:
        if future.cancelled():
            continue
        try:
            future.result()
        except Exception:  # noqa: BLE001 - original failure is re-raised after all writers drain
            pass


def _label(stage: str, progress_label: Callable[[Any], str] | None, item: Any) -> str:
    if progress_label is not None:
        return progress_label(item)
    return f"{stage} {item}"


def _error_result(item: Any, exc: Exception, on_error: Callable[[Any, Exception], dict[str, Any]] | None) -> dict[str, Any]:
    if on_error is not None:
        return on_error(item, exc)
    return {"item": item, "ok": False, "error": str(exc)[:300]}


def _collect(
    pairs: list[tuple[Any, dict[str, Any]]],
    items: list[Any],
    result_order: str,
) -> list[dict[str, Any]]:
    if result_order == "completion":
        return [result for _, result in pairs]
    by_item: dict[Any, dict[str, Any]] = {}
    for item, result in pairs:
        by_item[item] = result
    return [by_item[item] for item in items if item in by_item]


class ClaimLoopOutcome(NamedTuple):
    """Orchestration primitives returned by run_unit_claim_loop; the executor
    shell assembles its own summary dict from these (keys/derivations stay
    executor-specific)."""

    reclaimed: int
    processed_this_run: int
    results: list[dict[str, Any]]
    counts: dict[str, int]
    cancelled: bool


def run_unit_claim_loop(
    *,
    group_key: str,
    run_one: Callable[[dict[str, Any]], dict[str, Any]],
    worker_count: int,
    reclaim: str = "each_round",
    reclaim_stale_minutes: int = 30,
    marking: str = "per_unit",
    rounds: str = "until_drained",
    capacity: int | None = None,
    total_limit: int | None = None,
    cancel_check: CancelCheck | None = None,
    progress_emit: Callable[[str], None] | None = None,
    progress_prepared: str | None = None,
    progress_running: str | None = None,
    progress_finished: str | None = None,
    progress_every: int | None = None,
    task_run_id: int | None = None,
    thread_name_prefix: str = "unit-claim",
    serial_when_single: bool = False,
    serial_claim_limit: int = 1,
    batch_claim_limit: int | None = None,
    batch_cancel: bool = False,
    on_batch_done: Callable[[list[dict[str, Any]], list[dict[str, Any]]], None] | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> ClaimLoopOutcome:
    """Orchestrate the claim-into-pool execution skeleton over data_sync_units
    (CONSOLIDATE-001 P3c).

    Replaces the inline ``reclaim → fill_queue(claim) → ThreadPool → mark →
    count`` copy. The continuous claim-into-pool fill (claim a ``needed`` batch
    as worker capacity frees, never draining the pool between batches) is a
    *different* control flow from run_parallel_pool's fixed-list one-at-a-time
    pull, so it lives here as its own primitive rather than wrapping that one —
    folding it into run_parallel_pool would change the claim batching the 性能
    铁律 forbids touching.

    P3c implements the shape fundamental_gap needs: ``rounds="until_drained"`` (one
    continuous fill loop), ``reclaim="initial"`` (reclaim once up front),
    ``marking="per_unit"`` (``run_one`` self-marks via mark_unit_*; this loop does
    not mark). The injected pieces (``run_one`` business + its own marking,
    prepare/planning, group_key, adaptive split) stay executor-specific.

    P3d-1 adds the serial path fundamental_incremental needs: when
    ``serial_when_single`` and ``worker_count <= 1``, claim ``serial_claim_limit``
    at a time and run inline (no pool), emitting ``progress_running`` once per claim
    iteration and no ``progress_finished`` — verbatim from incremental's
    ``worker_count<=1`` branch. ``serial_when_single`` defaults False so gap (and any
    pool-only executor) keeps the ThreadPool path unchanged even at worker_count 1.
    Modes not yet needed (``reclaim="each_round"``, ``marking="bulk"``,
    ``rounds="replan"``) raise — extended per-evidence as their executor folds in.

    性能铁律: max_workers=worker_count, the ``worker_count``-derived fill ceiling
    (``capacity``), the ``remaining_capacity`` truncation, the claim ``limit``
    (=needed in pool / =serial_claim_limit in serial), the single-pop/resubmit
    cadence, the ``cancel_check`` positions and the ``progress_every`` emission
    cadence are transcribed verbatim from the source loops.
    """
    if marking != "per_unit":
        raise NotImplementedError(f"marking={marking!r} lands with its executor in P3d")
    if rounds not in ("until_drained", "batch_drain"):
        raise NotImplementedError(f"rounds={rounds!r} lands with its executor in P3d")
    if reclaim not in ("initial", "none"):
        raise NotImplementedError(f"reclaim={reclaim!r} lands with its executor in P3d")

    reclaimed = 0
    if reclaim == "initial":
        if checkpoint is not None:
            checkpoint(f"{thread_name_prefix}.before_reclaim")
        reclaimed = reclaim_stale_units(group_key=group_key, stale_minutes=reclaim_stale_minutes)

    fill_ceiling = capacity if capacity is not None else worker_count
    every = progress_every if progress_every is not None else max(worker_count, 8)
    processed_this_run = 0
    results: list[dict[str, Any]] = []
    cancelled = False

    if progress_emit and progress_prepared:
        progress_emit(progress_prepared)

    if rounds == "batch_drain":
        # claim a batch, drain it (serial inline or one run_parallel_pool call), re-claim.
        # The two-primitive composition market_validator / news_providers use. ``batch_cancel``
        # picks the within-batch cancel semantics: False → the batch drains fully and cancel is
        # only checked at the round top (market_validator); True → cancel_check flows into
        # run_parallel_pool so a round can stop mid-batch (news, which then releases the
        # unclaimed-but-running units via on_batch_done). ``on_batch_done(claimed, batch)`` runs
        # after each round for executor-specific post-processing (news's release + progress).
        bc_limit = batch_claim_limit if batch_claim_limit is not None else worker_count
        while True:
            if checkpoint is not None:
                checkpoint(f"{thread_name_prefix}.before_claim")
            if cancel_check and cancel_check():
                cancelled = True
                break
            claimed = claim_sync_units(group_key=group_key, limit=bc_limit, task_run_id=task_run_id)
            if not claimed:
                break
            if worker_count <= 1 and not batch_cancel:
                batch = []
                for unit in claimed:
                    if checkpoint is not None:
                        checkpoint(f"{thread_name_prefix}.before_unit")
                    batch.append(run_one(unit))
            else:
                batch = run_parallel_pool(
                    claimed, run_one, worker_count=worker_count, result_order="completion",
                    cancel_check=(cancel_check if batch_cancel else None), progress_stage=thread_name_prefix,
                    checkpoint=checkpoint,
                )
            results.extend(batch)
            processed_this_run += len(batch)
            if on_batch_done is not None:
                on_batch_done(claimed, batch)
            if progress_emit and progress_running:
                progress_emit(progress_running)
        # batch_drain emits no progress_finished (mirrors the per-round-only progress)
    elif serial_when_single and worker_count <= 1:
        while True:
            if checkpoint is not None:
                checkpoint(f"{thread_name_prefix}.before_claim")
            if cancel_check and cancel_check():
                cancelled = True
                break
            claimed = claim_sync_units(group_key=group_key, limit=serial_claim_limit, task_run_id=task_run_id)
            if not claimed:
                break
            for unit in claimed:
                if checkpoint is not None:
                    checkpoint(f"{thread_name_prefix}.before_unit")
                results.append(run_one(unit))
                processed_this_run += 1
            if progress_emit and progress_running:
                progress_emit(progress_running)
        # serial path emits no progress_finished — mirrors incremental's per-iteration-only progress
    else:
        def remaining_capacity() -> int:
            if total_limit is None:
                return fill_ceiling
            return max(total_limit - processed_this_run - len(futures), 0)

        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix=thread_name_prefix) as executor:
            futures: dict[Any, dict[str, Any]] = {}

            def fill_queue() -> None:
                if checkpoint is not None:
                    checkpoint(f"{thread_name_prefix}.before_claim")
                if cancel_check and cancel_check():
                    return
                needed = min(max(fill_ceiling - len(futures), 0), remaining_capacity())
                if needed <= 0:
                    return
                for unit in claim_sync_units(group_key=group_key, limit=needed, task_run_id=task_run_id):
                    context = copy_context()
                    futures[executor.submit(context.run, run_one, unit)] = unit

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
                if progress_emit and progress_running and (processed_this_run % every == 0):
                    progress_emit(progress_running)
                if total_limit is not None and processed_this_run >= total_limit:
                    break
                fill_queue()
        if progress_emit and progress_finished:
            progress_emit(progress_finished)
    counts = unit_status_counts(group_key)
    return ClaimLoopOutcome(
        reclaimed=reclaimed,
        processed_this_run=processed_this_run,
        results=results,
        counts=counts,
        cancelled=cancelled,
    )


class ReplanLoopOutcome(NamedTuple):
    """Orchestration primitives returned by run_unit_replan_loop."""

    rounds: int
    results: list[dict[str, Any]]
    reclaimed: int
    counts: dict[str, int]
    cancelled: bool


def run_unit_replan_loop(
    *,
    group_key: str,
    plan_round: Callable[[], dict[str, Any]],
    process_batch: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
    claim_limit: int,
    max_rounds: int,
    run_until_empty: bool,
    reclaim: str = "each_round",
    reclaim_stale_minutes: int = 60,
    cancel_check: CancelCheck | None = None,
    on_round_prepared: Callable[[], None] | None = None,
    should_continue: Callable[[dict[str, Any], int], bool] | None = None,
    release_claimed: Callable[[list[dict[str, Any]]], None] | None = None,
    task_run_id: int | None = None,
) -> ReplanLoopOutcome:
    """The third cadence family: a re-planning outer round wrapped around an inner
    claim-drain (CONSOLIDATE-001 P3f). announcement_parser / event_extractor share
    this 2-layer skeleton — each round re-fetches a fresh candidate window, prepares
    new units, optionally reclaims, then drains them — but differ in the executor-
    specific parts, which are injected, NOT branched in:

    - ``plan_round() -> {"has_rows": bool, "inserted": int}``: re-fetch the next
      candidate window (managing its own cursor), prepare the units, return whether
      rows were found + how many were freshly inserted. No rows → the loop stops.
    - ``process_batch(claimed) -> list``: process one claimed batch. This stays
      executor-specific because the marking strategy differs from run_unit_claim_loop's
      per-unit self-marking: announcement's light path and event both **bulk-mark**
      (mark_units_ok_bulk) a whole batch's OKs after a custom batch upsert, which a
      generic run_parallel_pool + mark cannot reproduce faithfully.
    - ``reclaim`` cadence: ``each_round`` (announcement), ``initial`` (event), ``none``.
    - ``on_round_prepared()``: runs after the round's reclaim, before its inner drain
      (the "prepared" progress emit), preserving each executor's emit order.
    - ``should_continue(plan, claimed_this_round) -> bool``: round-termination predicate.
      Default (None) = announcement's ``not (claimed==0 and no fresh inserts) and
      run_until_empty``. event passes its own (``candidates non-empty and run_until_empty``)
      and returns ``has_rows=True`` every round so the final empty fetch still counts as a
      round, matching its ``while rounds < max_rounds`` shape.
    - ``release_claimed(claimed)``: when provided (event), opt into checking cancel *after*
      each claim and releasing the just-claimed batch (RUNNING→PENDING) before stopping;
      None (announcement) → that mid-claim check is skipped entirely.

    A separate orchestrator from run_unit_claim_loop by design — the round-outer +
    bulk-mark cadence is folded here, never branched into the now-capped claim loop.
    性能铁律: the round count, claim ``limit``, reclaim cadence, and round-termination
    are transcribed verbatim per executor (default termination = announcement's).
    """
    if reclaim not in ("each_round", "initial", "none"):
        raise NotImplementedError(f"reclaim={reclaim!r} not supported")

    results: list[dict[str, Any]] = []
    rounds = 0
    cancelled = False
    reclaimed = 0
    if reclaim == "initial":
        reclaimed += reclaim_stale_units(group_key=group_key, stale_minutes=reclaim_stale_minutes)

    while True:
        if cancel_check and cancel_check():
            cancelled = True
            break
        if rounds >= max_rounds:
            break
        plan = plan_round()
        if not plan.get("has_rows"):
            break
        rounds += 1
        if reclaim == "each_round":
            reclaimed += reclaim_stale_units(group_key=group_key, stale_minutes=reclaim_stale_minutes)
        if on_round_prepared is not None:
            on_round_prepared()

        claimed_this_round = 0
        while True:
            if cancel_check and cancel_check():
                cancelled = True
                break
            claimed = claim_sync_units(group_key=group_key, limit=claim_limit, task_run_id=task_run_id)
            if not claimed:
                break
            # event_extractor cancels *after* a claim and releases the just-claimed batch back
            # to PENDING before stopping; providing release_claimed opts into that mid-claim
            # cancel check (one concern, one param). announcement passes None → never checks.
            if release_claimed is not None and cancel_check and cancel_check():
                release_claimed(claimed)
                cancelled = True
                break
            claimed_this_round += len(claimed)
            results.extend(process_batch(claimed))
        if cancelled:
            break
        if should_continue is not None:
            if not should_continue(plan, claimed_this_round):
                break
        else:
            if claimed_this_round == 0 and not int(plan.get("inserted") or 0):
                break
            if not run_until_empty:
                break

    return ReplanLoopOutcome(
        rounds=rounds, results=results, reclaimed=reclaimed,
        counts=unit_status_counts(group_key), cancelled=cancelled,
    )
