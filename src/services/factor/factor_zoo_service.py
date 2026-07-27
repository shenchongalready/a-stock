from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Callable

import pandas as pd

from src.infrastructure.task_queue import enqueue_task_run
from src.repositories.timescale_store import TimescaleAnalyticsStore, TimescaleHistoricalStore
from src.quant.data_adapter import forward_return, market_rows_to_panel, panel_to_snapshot_rows
from src.quant.factors import evaluate_factor, get_factor, list_factors
from src.services.data_sync.task_run_service import (
    create_task_run,
    get_task_run,
    get_task_run_by_idempotency_key,
    mark_task_failed,
)
from src.services.factor.factor_bench_control import (
    FactorBenchInFlight,
    acquire_factor_bench_flight,
    build_factor_bench_idempotency_key,
    latest_bench_data_version,
    normalize_codes as _normalize_codes,
    release_acquired_factor_bench_flight,
)
from src.services.factor.factor_catalog_service import build_factor_catalog
from src.services.factor.factor_validation_result import (
    build_factor_metadata,
    calculate_validation_stats as _validation_stats,
    summarize_validation_rows,
)
from src.services.factor.factor_zoo_market import load_qfq_market_rows
from src.utils.dates import flexible_date_value as _date_value


FACTOR_ZOO_SOURCE = "alpha_zoo"
FACTOR_ZOO_QUERY_VERSION = "alpha_zoo_v2_unitfix"
_ANALYTICS_STORE = TimescaleAnalyticsStore()
_HISTORICAL_STORE = TimescaleHistoricalStore()


ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def factor_catalog(*, zoo: str | None = None, guard_status: str | None = None, limit: int = 500, offset: int = 0) -> dict[str, Any]:
    return build_factor_catalog(
        _HISTORICAL_STORE,
        query_version=FACTOR_ZOO_QUERY_VERSION,
        factor_loader=list_factors,
        zoo=zoo,
        guard_status=guard_status,
        limit=limit,
        offset=offset,
    )


def enqueue_factor_bench(
    *,
    payload: dict[str, Any],
    created_by_user_id: int | None = None,
    account_id: int | None = None,
    idempotency_key: str | None = None,
    dispatch: bool = True,
) -> dict[str, Any]:
    request = _bench_payload(payload)
    timeout_seconds = int(payload.get("timeout_seconds") or 1800)
    # Client keys remain accepted for request compatibility, but cannot bypass the
    # server-owned canonical factor/window/parameter identity.
    _ = idempotency_key
    automatic_key = build_factor_bench_idempotency_key(
        request,
        query_version=FACTOR_ZOO_QUERY_VERSION,
        data_version=latest_bench_data_version(),
        created_by_user_id=created_by_user_id,
        account_id=account_id,
    )
    flight = acquire_factor_bench_flight(
        request,
        owner=automatic_key,
        ttl_seconds=timeout_seconds + 300,
    )
    if not flight.acquired:
        if flight.existing_owner == automatic_key:
            existing = get_task_run_by_idempotency_key(automatic_key)
            if existing is not None:
                return {"task": existing, "dispatch": None}
        raise FactorBenchInFlight("factor bench already running for the same factor/window")

    task_payload = {**request, "_bench_flight": flight.task_payload()}
    try:
        task = create_task_run(
            task_type="quant.factor_bench",
            payload=task_payload,
            idempotency_key=automatic_key,
            created_by_user_id=created_by_user_id,
            account_id=account_id,
            max_retries=0,
            timeout_seconds=timeout_seconds,
        )
    except Exception:
        try:
            existing = get_task_run_by_idempotency_key(automatic_key)
        except Exception:  # noqa: BLE001 - preserve the original create failure
            existing = None
        if existing is not None:
            if existing.get("status") not in {"queued", "running"}:
                release_acquired_factor_bench_flight(flight)
            return {"task": existing, "dispatch": None}
        release_acquired_factor_bench_flight(flight)
        raise
    dispatch_result = None
    if dispatch and task.get("status") == "queued":
        try:
            dispatch_result = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            release_acquired_factor_bench_flight(flight)
            raise
    elif task.get("status") not in {"queued", "running"}:
        release_acquired_factor_bench_flight(flight)
    return {"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch_result}


def run_factor_bench(
    payload: dict[str, Any],
    *,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    request = _bench_payload(payload)
    definitions = [get_factor(factor_id) for factor_id in request["factor_ids"]]
    total = max(1, len(definitions))
    if progress_callback:
        progress_callback(0, total, "factor bench prepared")
    loaded = load_market_rows(
        ts_codes=request.get("ts_codes") or None,
        start_date=request["start_date"],
        end_date=request["end_date"],
        lookback_days=max(defn.min_warmup_bars for defn in definitions),
        max_symbols=request["max_symbols"],
        include_meta=True,
    )
    if isinstance(loaded, dict):
        rows = list(loaded.get("rows") or [])
        market_meta = dict(loaded.get("meta") or {})
    else:  # compatibility for tests/callers monkeypatching the historical list seam
        rows = list(loaded or [])
        market_meta = {
            "price_basis": "qfq",
            "degraded": False,
            "degrade_reasons": [],
            "input_symbol_count": len({str(row.get("ts_code") or "") for row in rows}),
            "eligible_symbol_count": len({str(row.get("ts_code") or "") for row in rows}),
            "dropped_symbol_count": 0,
            "missing_adj_factor_rows": 0,
            "dropped_quote_rows": 0,
        }
    panel = market_rows_to_panel(rows)
    close = panel.get("close", pd.DataFrame())
    if close.empty:
        return {
            "ok": False,
            "reason": "no eligible qfq market rows",
            "degraded": bool(market_meta.get("degraded")),
            "degrade_reasons": market_meta.get("degrade_reasons") or [],
            "market_data_meta": market_meta,
            "factors": [],
            "rows_written": 0,
            "stats_written": 0,
        }

    start = request["start_date"]
    end = request["end_date"]
    fwd_returns = forward_return(close, request["horizon_days"])  # 简单前瞻收益·IC 标签(rank_ic 口径无关)
    data_latest_date = max(close.index)
    ingest_batch_id = f"alpha_zoo:{datetime.now().isoformat(timespec='seconds')}"
    factor_results: list[dict[str, Any]] = []
    total_snapshots = 0
    total_stats = 0
    for index, definition in enumerate(definitions, start=1):
        if cancel_check and cancel_check():
            return {"cancelled": True, "processed": index - 1, "factors": factor_results}
        values = evaluate_factor(definition, panel).loc[start:end]
        snapshots = 0
        if not request["validation_only"]:
            metadata = build_factor_metadata(definition, request, query_version=FACTOR_ZOO_QUERY_VERSION)
            snapshot_rows = panel_to_snapshot_rows(
                values,
                factor_name=definition.id,
                source=FACTOR_ZOO_SOURCE,
                metadata=metadata,
            )
            snapshots = _ANALYTICS_STORE.upsert_factor_snapshots(snapshot_rows, ingest_batch_id=ingest_batch_id)
        stats_rows = _validation_stats(
            values=values,
            fwd_returns=fwd_returns,
            quantiles=request["quantiles"],
            min_samples_per_date=request["min_samples_per_date"],
        )
        stats = _HISTORICAL_STORE.upsert_factor_validation_daily_stats(
            factor=definition.id,
            horizon_days=request["horizon_days"],
            window_days=request["window_days"],
            quantiles=request["quantiles"],
            min_samples_per_date=request["min_samples_per_date"],
            data_latest_date=data_latest_date,
            rows=stats_rows,
            query_version=FACTOR_ZOO_QUERY_VERSION,
        )
        total_snapshots += snapshots
        total_stats += stats
        summary = summarize_validation_rows(stats_rows)
        factor_results.append(
            {
                "id": definition.id,
                "zoo": definition.zoo,
                "snapshots_written": snapshots,
                "validation_rows_written": stats,
                "window": request["window_days"],
                **summary,
            }
        )
        if progress_callback:
            progress_callback(index, total, f"factor bench {definition.id}")
    return {
        "ok": True,
        "query_version": FACTOR_ZOO_QUERY_VERSION,
        "source": FACTOR_ZOO_SOURCE,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "horizon_days": request["horizon_days"],
        "window_days": request["window_days"],
        "factor_count": len(definitions),
        "rows_written": total_snapshots,
        "stats_written": total_stats,
        "ingest_batch_id": ingest_batch_id,
        "degraded": bool(market_meta.get("degraded")),
        "degrade_reasons": market_meta.get("degrade_reasons") or [],
        "market_data_meta": market_meta,
        "factors": factor_results,
    }


def load_market_rows(
    *,
    ts_codes: list[str] | None,
    start_date: date,
    end_date: date,
    lookback_days: int,
    max_symbols: int,
    include_meta: bool = False,
) -> list[dict[str, Any]] | dict[str, Any]:
    rows, meta = load_qfq_market_rows(
        ts_codes=ts_codes,
        start_date=start_date,
        end_date=end_date,
        lookback_days=lookback_days,
        max_symbols=max_symbols,
    )
    return {"rows": rows, "meta": meta} if include_meta else rows


def _bench_payload(payload: dict[str, Any]) -> dict[str, Any]:
    factor_ids = list(
        dict.fromkeys(str(item).strip().lower() for item in (payload.get("factor_ids") or []) if str(item).strip())
    )
    if not factor_ids:
        raise ValueError("factor_ids is required")
    for factor_id in factor_ids:
        get_factor(factor_id)
    start = _date_value(payload.get("start_date")) or date.today() - timedelta(days=365)
    end = _date_value(payload.get("end_date")) or date.today()
    if start > end:
        start, end = end, start
    validation_only = payload.get("validation_only", True)
    if not isinstance(validation_only, bool):
        raise ValueError("validation_only must be a boolean")
    return {
        "factor_ids": factor_ids,
        "ts_codes": _normalize_codes(payload.get("ts_codes")),
        "start_date": start,
        "end_date": end,
        "horizon_days": max(1, min(int(payload.get("horizon_days") or 20), 120)),
        "window_days": max(60, min(int(payload.get("window_days") or 365), 3650)),
        "quantiles": max(2, min(int(payload.get("quantiles") or 5), 10)),
        "min_samples_per_date": max(2, min(int(payload.get("min_samples_per_date") or 20), 1000)),
        "max_symbols": max(2, min(int(payload.get("max_symbols") or 500), 5000)),
        "validation_only": validation_only,
    }
