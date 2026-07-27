from __future__ import annotations

import logging
import hashlib
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import text

from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.infrastructure.postgres import fetch_all
from src.infrastructure.tushare_client import TushareClientError
from src.repositories import risk_model_repository
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.ops import config_service
from src.services.data_sync.data_sync_unit_service import (
    mark_unit_failed,
    mark_unit_ok,
    mark_unit_skipped,
    prepare_sync_units,
    reclaim_stale_units,
    release_running_units,
    unit_status_counts,
)
from src.services.data_sync.unit_runner import run_parallel_pool, run_unit_claim_loop
from src.services.factor.factor_service import build_factor_snapshot_rows, compute_factor_snapshot, persist_factor_snapshot_rows
from src.services.factor.factor_snapshot_document_service import upsert_factor_snapshot_document
from src.services.news_service import sync_news
from src.services.market.tradable_universe_service import filter_tradable_codes


logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]
NEWS_PROVIDER_MAX_WORKERS = 12
NEWS_PROVIDER_CLAIM_MULTIPLIER = 20
NEWS_PROVIDER_DEFAULT_WINDOW_DAYS = 90
CNINFO_PAGE_SIZE_LIMIT = 50
CNINFO_MAX_ADAPTIVE_SPLIT_DEPTH = 10
_TIMESCALE_STORE = TimescaleHistoricalStore()


def list_backfill_universe(
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    ts_codes: list[str] | None = None,
    max_symbols: int = 10000,
) -> list[str]:
    start_date = _coerce_date(start_date)
    end_date = _coerce_date(end_date)
    explicit = _normalize_codes(ts_codes)
    if explicit:
        return explicit[: _safe_limit(max_symbols)]
    where: list[str] = []
    params: dict[str, Any] = {"limit": _safe_limit(max_symbols)}
    if start_date:
        where.append("trade_date >= :start_date")
        params["start_date"] = start_date
    if end_date:
        where.append("trade_date <= :end_date")
        params["end_date"] = end_date
    quote_filter = "WHERE " + " AND ".join(where) if where else ""
    rows = fetch_all(
        f"""
        WITH quote_symbols AS (
            SELECT ts_code, MAX(trade_date) AS latest_trade_date
            FROM ts_daily_quotes
            {quote_filter}
            GROUP BY ts_code
        )
        SELECT q.ts_code
        FROM quote_symbols q
        LEFT JOIN stock_metadata m ON m.ts_code = q.ts_code
        WHERE COALESCE(m.status, 'L') = 'L'
        ORDER BY q.latest_trade_date DESC, q.ts_code
        LIMIT :limit
        """,
        params,
    )
    candidates = [str(row.get("ts_code")).upper() for row in rows if row.get("ts_code")]
    filtered = filter_tradable_codes(candidates, as_of_date=end_date, require_entry=True)
    return [str(code).upper() for code in filtered.get("ts_codes") or []]


def backfill_adj_factors_for_universe(
    *,
    start_date: date,
    end_date: date | None = None,
    ts_codes: list[str] | None = None,
    max_symbols: int = 10000,
    workers: int | None = None,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    if not config_service.is_system_tushare_configured():
        raise TushareClientError("Tushare missing; configure it in admin settings")
    start = _coerce_date(start_date) or date.today()
    end = _coerce_date(end_date) or date.today()
    trade_dates = _open_trade_dates_for_adj_backfill(start, end)
    worker_count = config_service.get_system_tushare_parallel_workers(workers)
    if progress_callback:
        progress_callback(0, len(trade_dates), "adj factor by-date backfill prepared")

    def run_one(trade_date: date) -> dict[str, Any]:
        client = config_service.make_system_tushare_client()
        rows = client.adj_factor_by_date(trade_date)
        written = _TIMESCALE_STORE.upsert_adj_factors(
            [
                {
                    "ts_code": row.get("ts_code"),
                    "trade_date": _coerce_date(row.get("trade_date")) or trade_date,
                    "adj_factor": _to_decimal(row.get("adj_factor")),
                }
                for row in rows
            ],
            ingest_batch_id=f"adj_factor_backfill_by_date:{trade_date.isoformat()}",
        )
        return {
            "trade_date": trade_date.isoformat(),
            "ok": True,
            "synced": len(rows),
            "timescale_synced": int(written or 0),
        }

    results = _run_parallel(
        trade_dates,
        worker_count=worker_count,
        run_one=run_one,
        progress_stage="adj factor by-date",
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )
    return _summary(
        task="market.adj_factor_backfill",
        start_date=start,
        end_date=end,
        codes=[day.isoformat() for day in trade_dates],
        workers=worker_count,
        results=results,
        synced_key="synced",
        timescale_key="timescale_synced",
        extra={
            "sync_mode": "by_trade_date",
            "trade_date_count": len(trade_dates),
            "legacy_call_model": "previously one get_adj_factor call per ts_code",
            "call_count_model": "one adj_factor_by_date call per open trade_date",
            "requested_ts_code_filter_ignored": bool(ts_codes),
            "note": "universe adj factor backfill intentionally writes full-market by date; single-stock on-demand paths remain unchanged",
        },
    )


def recompute_factor_snapshots_for_universe(
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    ts_codes: list[str] | None = None,
    max_symbols: int = 10000,
    include_external: bool = False,
    workers: int | None = None,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    if checkpoint is not None:
        checkpoint("research_snapshot.factor_snapshot.prepare")
    start = _coerce_date(start_date)
    end = _coerce_date(end_date) or date.today()
    codes = list_backfill_universe(
        start_date=start,
        end_date=end,
        ts_codes=ts_codes,
        max_symbols=max_symbols,
    )
    configured_workers = config_service.get_system_tushare_parallel_workers(workers)
    worker_count = max(1, min(int(configured_workers), 4 if not include_external else configured_workers))
    if progress_callback:
        progress_callback(0, len(codes), "factor snapshot recompute prepared")
    try:
        from src.services.event.event_factor_service import event_factor_global_context

        event_global_context = event_factor_global_context(days=365)
    except Exception:
        event_global_context = None

    # PA-perf ③-1：regime 循环外预取一次（按 latest_trade_date 单值、全股同），省 per-stock 5000 次
    # compute_market_regime() Redis 往返+反序列化；传入值 == 缓存命中值（等价），并消除 mid-run TTL 翻转。
    try:
        from src.services.market.market_regime_service import compute_market_regime

        market_regime = compute_market_regime()
    except Exception:
        market_regime = None

    # PA-perf ③-2：stock context 循环外批量预取（全 universe 一次 ~9 查询）替 per-stock 9 查询 × N(真 587s)。
    # 批量切片 ctx == 单股 _load_stock_context(同 列/order/limit/dedup);失败 → {} → run_one 回退单股(graceful)。
    try:
        from src.services.factor.factor_parts.context_batch import load_stock_contexts_batch

        stock_contexts = load_stock_contexts_batch(codes)
    except Exception:
        stock_contexts = {}

    def run_one(code: str) -> dict[str, Any]:
        if checkpoint is not None:
            checkpoint("research_snapshot.factor_snapshot.before_compute")
        snapshot = compute_factor_snapshot(
            code,
            include_external=include_external,
            persist=False,
            event_global_context=event_global_context,
            market_regime=market_regime,
            stock_context=stock_contexts.get(str(code).upper()),
        )
        factor_rows = build_factor_snapshot_rows(snapshot)
        if checkpoint is not None:
            checkpoint("research_snapshot.factor_snapshot.after_compute")
        # PM-3b 子项1：双写 full doc（/factors 读路径物化）。data_as_of = 快照实际数据日（factor_date,
        # DE-FAB 诚实锚）。仅标准快照（include_external=False）入 doc;doc 写失败不阻塞 long 持久化。
        if not include_external:
            try:
                snap_date = _coerce_date(str(snapshot.get("factor_date") or "")[:10])
                if snap_date is not None:
                    if checkpoint is not None:
                        checkpoint("research_snapshot.factor_snapshot.before_document_persist")
                    upsert_factor_snapshot_document(
                        ts_code=code, factor_date=snap_date, data_as_of=snap_date, document=snapshot
                    )
            except TaskExecutionHalt:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("factor snapshot document upsert failed code=%s err=%s", code, exc)
        return {
            "ts_code": code,
            "ok": True,
            "composite_score": snapshot.get("composite_score"),
            "timescale_synced": 0,
            "_factor_rows": factor_rows,
            "_factor_row_count": len(factor_rows),
            "missing": (snapshot.get("summary") or {}).get("missing") or [],
        }

    parallel_kwargs = dict(
        worker_count=worker_count,
        run_one=run_one,
        progress_stage="factor snapshot",
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )
    results = (
        _run_parallel(codes, **parallel_kwargs, checkpoint=checkpoint)
        if checkpoint is not None
        else _run_parallel(codes, **parallel_kwargs)
    )
    factor_rows: list[dict[str, Any]] = []
    for item in results:
        rows = item.pop("_factor_rows", []) or []
        if item.get("ok") and rows:
            factor_rows.extend(rows)
    if checkpoint is not None:
        checkpoint("research_snapshot.factor_snapshot.before_bulk_persist")
    bulk_synced = persist_factor_snapshot_rows(
        factor_rows,
        ingest_batch_id=f"factor_snapshot_universe:{datetime.now().isoformat(timespec='seconds')}",
    )
    if bulk_synced:
        for item in results:
            if item.get("ok"):
                item["timescale_synced"] = int(item.pop("_factor_row_count", 0) or 0)
    else:
        for item in results:
            item.pop("_factor_row_count", None)
    return _summary(
        task="factor.snapshot_backfill",
        start_date=start,
        end_date=end,
        codes=codes,
        workers=worker_count,
        results=results,
        synced_key=None,
        timescale_key="timescale_synced",
        extra={
            "include_external": bool(include_external),
            "bulk_timescale_synced": int(bulk_synced or 0),
            "note": "current full-universe factor snapshots recomputed from latest local inputs; not historical as-of replay",
        },
    )


def recompute_factor_snapshot_for_code(ts_code: str) -> dict[str, Any]:
    """单股因子快照物化（PM-3b 子项1 按需 refresh task）：compute → 持久化 long 投影 + full doc。

    与 universe 批量同口径（include_external=False、data_as_of=factor_date),供 /factors stale/miss
    异步刷。读路径纯读,写在此（refresh job)。
    """
    code = str(ts_code or "").upper()
    snapshot = compute_factor_snapshot(code, include_external=False, persist=False)
    factor_rows = build_factor_snapshot_rows(snapshot)
    synced = persist_factor_snapshot_rows(
        factor_rows,
        ingest_batch_id=f"factor_snapshot_refresh:{code}:{datetime.now().isoformat(timespec='seconds')}",
    )
    snap_date = _coerce_date(str(snapshot.get("factor_date") or "")[:10])
    doc_written = False
    if snap_date is not None:
        upsert_factor_snapshot_document(ts_code=code, factor_date=snap_date, data_as_of=snap_date, document=snapshot)
        doc_written = True
    return {
        "ts_code": code,
        "ok": True,
        "timescale_synced": int(synced or 0),
        "document_written": doc_written,
        "factor_date": snap_date.isoformat() if snap_date else None,
        "composite_score": snapshot.get("composite_score"),
    }


def backfill_news_providers(
    *,
    start_date: date,
    end_date: date | None = None,
    sources: list[str] | None = None,
    ts_codes: list[str] | None = None,
    max_symbols: int = 300,
    limit_per_source: int = 50,
    window_days: int = NEWS_PROVIDER_DEFAULT_WINDOW_DAYS,
    workers: int | None = None,
    task_run_id: int | None = None,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    start = _coerce_date(start_date) or date.today()
    end = _coerce_date(end_date) or date.today()
    selected_sources = _normalize_sources(sources)
    supported = [source for source in selected_sources if source in {"cninfo", "gdelt"}]
    skipped_sources = [
        {
            "source": source,
            "reason": "provider is recent/forward-only or lacks reliable historical window replay",
        }
        for source in selected_sources
        if source not in {"cninfo", "gdelt"}
    ]
    requested_window_days = int(window_days or NEWS_PROVIDER_DEFAULT_WINDOW_DAYS)
    effective_window_days = max(1, min(requested_window_days, NEWS_PROVIDER_DEFAULT_WINDOW_DAYS))
    effective_limit_per_source = max(1, min(int(limit_per_source or 50), 100))
    cninfo_page_cap = min(effective_limit_per_source, CNINFO_PAGE_SIZE_LIMIT)
    windows = _date_windows(start, end, days=effective_window_days)
    codes = list_backfill_universe(
        start_date=start,
        end_date=end,
        ts_codes=ts_codes,
        max_symbols=max_symbols,
    )

    tasks: list[dict[str, Any]] = []
    if "gdelt" in supported:
        for win_start, win_end in windows:
            tasks.append({"source": "gdelt", "start_date": win_start, "end_date": win_end, "ts_code": None})
    if "cninfo" in supported:
        for code in codes:
            for win_start, win_end in windows:
                tasks.append({"source": "cninfo", "start_date": win_start, "end_date": win_end, "ts_code": code})

    configured_workers = config_service.get_system_tushare_parallel_workers(workers)
    worker_count = max(1, min(int(configured_workers), NEWS_PROVIDER_MAX_WORKERS))
    claim_batch_size = max(worker_count, worker_count * NEWS_PROVIDER_CLAIM_MULTIPLIER)
    group_key = _news_provider_group_key(
        start=start,
        end=end,
        sources=supported,
        codes=codes,
        window_days=effective_window_days,
        limit_per_source=effective_limit_per_source,
    )
    unit_plan = _news_provider_units(
        group_key=group_key,
        tasks=tasks,
        limit_per_source=effective_limit_per_source,
    )
    existing_counts = unit_status_counts(group_key)
    existing_total = sum(existing_counts.values())
    if existing_total >= len(unit_plan):
        prepared = {
            "group_key": group_key,
            "planned": len(unit_plan),
            "inserted": 0,
            "counts": existing_counts,
            "reused_existing_group": True,
        }
    else:
        prepared = prepare_sync_units(group_key=group_key, units=unit_plan, task_run_id=task_run_id)
    reclaimed = reclaim_stale_units(group_key=group_key, stale_minutes=30)
    initial_counts = unit_status_counts(group_key)
    total_units = sum(initial_counts.values())
    if progress_callback:
        done_units = initial_counts.get("OK", 0) + initial_counts.get("SKIPPED", 0)
        progress_callback(done_units, total_units, "news provider units prepared")

    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        source = str(unit.get("provider") or "")
        win_start = _coerce_date(unit.get("window_start")) or start
        win_end = _coerce_date(unit.get("window_end")) or end
        code = unit.get("entity_id") if unit.get("entity_type") == "stock" else None
        unit_id = int(unit["id"])
        try:
            result = sync_news(
                sources=[source],
                limit_per_source=effective_limit_per_source,
                ts_codes=[code] if code else None,
                days=max(1, (win_end - win_start).days + 1),
                start_date=win_start,
                end_date=win_end,
                dedup_similarity=False,
                process_downstream=False,
                track_batch=False,
                write_mode="light",
            )
            entry = {
                "unit_id": unit_id,
                "source": source,
                "ts_code": code,
                "start_date": win_start.isoformat(),
                "end_date": win_end.isoformat(),
                "ok": True,
                "fetched": int(result.get("fetched") or 0),
                "inserted": int(result.get("inserted") or result.get("saved") or 0),
                "updated": int(result.get("updated") or 0),
                "skipped": int(result.get("skipped") or 0),
                "batch_id": result.get("batch_id"),
            }
            split = _split_cninfo_capped_unit(
                group_key=group_key,
                unit=unit,
                unit_id=unit_id,
                code=str(code).upper() if code else None,
                win_start=win_start,
                win_end=win_end,
                fetched=entry["fetched"],
                rows_written=entry["inserted"] + entry["updated"],
                limit_per_source=effective_limit_per_source,
                page_cap=cninfo_page_cap,
                task_run_id=task_run_id,
            )
            if split.get("planned"):
                entry["split_due_to_page_cap"] = True
                entry["split_units_planned"] = int(split.get("planned") or 0)
                entry["split_units_added"] = int(split.get("inserted") or 0)
                entry["split_windows"] = split.get("windows") or []
            else:
                mark_unit_ok(
                    unit_id,
                    rows_fetched=entry["fetched"],
                    rows_written=entry["inserted"] + entry["updated"],
                    metadata={"result": entry},
                )
        except Exception as exc:  # noqa: BLE001
            entry = {
                "unit_id": unit_id,
                "source": source,
                "ts_code": code,
                "start_date": win_start.isoformat(),
                "end_date": win_end.isoformat(),
                "ok": False,
                "error": str(exc)[:300],
            }
            mark_unit_failed(
                unit_id,
                error_code=type(exc).__name__,
                error_summary=str(exc)[:1000],
                metadata={"result": entry},
            )
        return entry

    # Thin shell over run_unit_claim_loop's batch-drain cadence (CONSOLIDATE-001 P3d-3):
    # claim a big batch (limit=claim_batch_size) → drain via one run_parallel_pool call with
    # mid-batch cancel (batch_cancel=True) → re-claim. The per-round post-processing news owns
    # (release the claimed-but-unprocessed units after a cancelled batch, the split-aware total
    # recompute, the processed_units progress counter) runs in on_batch_done. reclaim +
    # reuse-existing-group short-circuit + the cninfo adaptive split (run_one) + summary stay in
    # the shell. 性能铁律: claim limit (=claim_batch_size), worker_count refill, mid-batch cancel
    # + release semantics, per-round progress are transcribed verbatim.
    processed_units = initial_counts.get("OK", 0) + initial_counts.get("FAILED", 0) + initial_counts.get("SKIPPED", 0)

    def on_batch_done(claimed: list[dict[str, Any]], batch_results: list[dict[str, Any]]) -> None:
        nonlocal processed_units, total_units
        processed_ids = {int(item["unit_id"]) for item in batch_results if item.get("unit_id") is not None}
        claimed_ids = {int(item["id"]) for item in claimed if item.get("id") is not None}
        unprocessed_ids = sorted(claimed_ids - processed_ids)
        if unprocessed_ids:
            release_running_units(unprocessed_ids, reason="news provider batch released after cancellation")
        processed_units += len(batch_results)
        if progress_callback:
            if any(int(item.get("split_units_added") or 0) for item in batch_results):
                total_units = sum(unit_status_counts(group_key).values())
            progress_callback(min(processed_units, total_units), total_units, "news provider units running")

    outcome = run_unit_claim_loop(
        group_key=group_key,
        run_one=run_one,
        worker_count=worker_count,
        reclaim="none",
        marking="per_unit",
        rounds="batch_drain",
        batch_claim_limit=claim_batch_size,
        batch_cancel=True,
        on_batch_done=on_batch_done,
        cancel_check=cancel_check,
        task_run_id=task_run_id,
        thread_name_prefix="news provider",
    )
    results = outcome.results

    final_counts = unit_status_counts(group_key)
    fetched = sum(int(item.get("fetched") or 0) for item in results)
    inserted = sum(int(item.get("inserted") or 0) for item in results)
    updated = sum(int(item.get("updated") or 0) for item in results)
    skipped = sum(int(item.get("skipped") or 0) for item in results)
    errors = final_counts.get("FAILED", 0)

    return {
        "task": "news.provider_backfill",
        "group_key": group_key,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "sources": selected_sources,
        "supported_sources": supported,
        "skipped_sources": skipped_sources,
        "requested_window_days": requested_window_days,
        "window_days": effective_window_days,
        "window_count": len(windows),
        "cninfo_adaptive_page_cap": cninfo_page_cap,
        "adaptive_split_count": sum(1 for item in results if item.get("split_due_to_page_cap")),
        "adaptive_split_units_added": sum(int(item.get("split_units_added") or 0) for item in results),
        "ts_code_count": len(codes),
        "parallel_workers": worker_count,
        "claim_batch_size": claim_batch_size,
        "planned_units": len(unit_plan),
        "prepared": prepared,
        "reclaimed_stale_units": reclaimed,
        "unit_status_counts": final_counts,
        "processed_units": final_counts.get("OK", 0) + final_counts.get("FAILED", 0) + final_counts.get("SKIPPED", 0),
        "ok_count": final_counts.get("OK", 0),
        "failed_count": errors,
        "fetched": fetched,
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        "cancelled": bool(final_counts.get("PENDING", 0) or final_counts.get("RUNNING", 0)),
        "sample": results[:30],
        "failed": [item for item in results if not item.get("ok")][:50],
        "note": "only cninfo and gdelt support bounded historical replay; units are persisted in data_sync_units and can be resumed",
    }


def _news_provider_group_key(
    *,
    start: date,
    end: date,
    sources: list[str],
    codes: list[str],
    window_days: int,
    limit_per_source: int,
) -> str:
    digest = hashlib.sha1(
        "|".join(
            [
                start.isoformat(),
                end.isoformat(),
                ",".join(sorted(sources)),
                ",".join(codes),
                str(int(window_days)),
                str(int(limit_per_source)),
            ]
        ).encode("utf-8")
    ).hexdigest()[:16]
    return f"news-provider:{start.isoformat()}:{end.isoformat()}:{digest}"


def _news_provider_units(
    *,
    group_key: str,
    tasks: list[dict[str, Any]],
    limit_per_source: int,
) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for task in tasks:
        source = str(task.get("source") or "")
        code = task.get("ts_code")
        win_start = _coerce_date(task.get("start_date"))
        win_end = _coerce_date(task.get("end_date"))
        entity_type = "stock" if code else "global"
        entity_id = str(code).upper() if code else "global"
        start_text = win_start.isoformat() if win_start else "none"
        end_text = win_end.isoformat() if win_end else "none"
        units.append(
            {
                "dataset": "news_articles",
                "provider": source,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "window_start": win_start,
                "window_end": win_end,
                "max_attempts": 3,
                "idempotency_key": f"{group_key}:{source}:{entity_type}:{entity_id}:{start_text}:{end_text}",
                "metadata": {
                    "source": source,
                    "limit_per_source": int(limit_per_source),
                    **(task.get("metadata") or {}),
                },
            }
        )
    return units


def _split_cninfo_capped_unit(
    *,
    group_key: str,
    unit: dict[str, Any],
    unit_id: int,
    code: str | None,
    win_start: date,
    win_end: date,
    fetched: int,
    rows_written: int,
    limit_per_source: int,
    page_cap: int,
    task_run_id: int | None,
) -> dict[str, Any]:
    if str(unit.get("provider") or "") != "cninfo":
        return {"planned": 0, "inserted": 0}
    if not code or fetched < page_cap or win_start >= win_end:
        return {"planned": 0, "inserted": 0}
    metadata = unit.get("metadata") or {}
    split_level = int(metadata.get("adaptive_split_level") or 0) + 1
    if split_level > CNINFO_MAX_ADAPTIVE_SPLIT_DEPTH:
        return {"planned": 0, "inserted": 0, "reason": "max_split_depth_reached"}

    midpoint = win_start + timedelta(days=(win_end - win_start).days // 2)
    child_ranges = [(win_start, midpoint), (midpoint + timedelta(days=1), win_end)]
    child_tasks = [
        {
            "source": "cninfo",
            "start_date": child_start,
            "end_date": child_end,
            "ts_code": code,
            "metadata": {
                "adaptive_split_level": split_level,
                "split_parent_unit_id": unit_id,
                "split_reason": "cninfo_page_cap",
                "parent_window_start": win_start.isoformat(),
                "parent_window_end": win_end.isoformat(),
                "parent_rows_fetched": int(fetched),
            },
        }
        for child_start, child_end in child_ranges
        if child_start <= child_end
    ]
    if not child_tasks:
        return {"planned": 0, "inserted": 0}

    child_units = _news_provider_units(
        group_key=group_key,
        tasks=child_tasks,
        limit_per_source=limit_per_source,
    )
    prepared = prepare_sync_units(group_key=group_key, units=child_units, task_run_id=task_run_id)
    windows = [
        {
            "start_date": task["start_date"].isoformat(),
            "end_date": task["end_date"].isoformat(),
        }
        for task in child_tasks
    ]
    mark_unit_skipped(
        unit_id,
        reason="split_due_to_cninfo_page_cap",
        rows_fetched=fetched,
        rows_written=rows_written,
        metadata={
            "adaptive_split": {
                "reason": "cninfo_page_cap",
                "page_cap": int(page_cap),
                "fetched": int(fetched),
                "split_level": split_level,
                "planned": int(prepared.get("planned") or 0),
                "inserted": int(prepared.get("inserted") or 0),
                "windows": windows,
            }
        },
    )
    return {
        "planned": int(prepared.get("planned") or 0),
        "inserted": int(prepared.get("inserted") or 0),
        "windows": windows,
    }


def _run_parallel(
    codes: list[str],
    *,
    worker_count: int,
    run_one: Callable[[str], dict[str, Any]],
    progress_stage: str,
    progress_callback: ProgressCallback | None,
    cancel_check: CancelCheck | None,
    checkpoint: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    # Thin adapter over the shared run_parallel_pool primitive (CONSOLIDATE-001 P3b).
    # Behaviour-preserving: _safe_run-wrapped run_one (catches + logs), input-order
    # results keyed by code, "<stage> <code>" progress; the future.result() except
    # path is dead-code-equivalent to the original (kept via on_error).
    return run_parallel_pool(
        codes,
        lambda code: _safe_run(code, run_one),
        worker_count=worker_count,
        cancel_check=cancel_check,
        progress=progress_callback,
        progress_stage=progress_stage,
        progress_label=lambda code: f"{progress_stage} {code}",
        on_error=lambda code, exc: {"ts_code": code, "ok": False, "error": str(exc)[:300]},
        result_order="preserve",
        checkpoint=checkpoint,
    )


def _safe_run(code: str, run_one: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    try:
        return run_one(code)
    except TaskExecutionHalt:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("data backfill item failed ts_code=%s err=%s", code, exc)
        return {"ts_code": code, "ok": False, "error": str(exc)[:300]}


def _summary(
    *,
    task: str,
    start_date: date | None,
    end_date: date,
    codes: list[str],
    workers: int,
    results: list[dict[str, Any]],
    synced_key: str | None,
    timescale_key: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    failed = [item for item in results if not item.get("ok")]
    out = {
        "task": task,
        "start_date": start_date.isoformat() if start_date else None,
        "end_date": end_date.isoformat(),
        "ts_code_count": len(codes),
        "processed_count": len(results),
        "ok_count": sum(1 for item in results if item.get("ok")),
        "failed_count": len(failed),
        "parallel_workers": workers,
        "total_timescale_synced": sum(int(item.get(timescale_key) or 0) for item in results),
        "cancelled": len(results) < len(codes),
        "failed": failed[:50],
        "sample": results[:20],
    }
    if synced_key:
        out["total_synced"] = sum(int(item.get(synced_key) or 0) for item in results)
    if extra:
        out.update(extra)
    return out


def _normalize_codes(values: list[str] | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        code = str(value or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(code)
    return out


def _open_trade_dates_for_adj_backfill(start: date, end: date) -> list[date]:
    try:
        dates = risk_model_repository.open_trade_dates(start_date=start, end_date=end)
    except Exception as exc:  # noqa: BLE001 - fresh dev DB may not have calendar yet
        logger.debug("adj factor by-date backfill trade calendar unavailable, fallback calendar days: %s", exc)
        dates = []
    if dates:
        return dates
    if start > end:
        start, end = end, start
    return [start + timedelta(days=index) for index in range((end - start).days + 1)]


def _to_decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001
        return None


def _safe_limit(value: int | None) -> int:
    return max(1, min(int(value or 10000), 10000))


def _coerce_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    text_value = str(value)
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            from datetime import datetime

            return datetime.strptime(text_value[:10], fmt).date()
        except ValueError:
            continue
    return None


def _date_windows(start: date, end: date, *, days: int) -> list[tuple[date, date]]:
    if start > end:
        start, end = end, start
    windows: list[tuple[date, date]] = []
    current = start
    while current <= end:
        win_end = min(end, current + timedelta(days=max(1, days) - 1))
        windows.append((current, win_end))
        current = win_end + timedelta(days=1)
    return windows


def _normalize_sources(sources: list[str] | None) -> list[str]:
    raw = sources or ["cninfo", "gdelt"]
    out: list[str] = []
    seen: set[str] = set()
    for value in raw:
        source = str(value or "").strip()
        if source and source not in seen:
            seen.add(source)
            out.append(source)
    return out
