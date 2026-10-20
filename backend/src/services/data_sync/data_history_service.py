"""DATA-HISTORY-001 by-date daily market history backfill.

This service only fills missing open trade dates with raw Tushare daily,
daily_basic, and adj_factor payloads.  It does not compute adjusted prices;
QC-2 consumers continue to apply qfq as close * adj_factor.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all
from src.infrastructure.tushare_client import TushareClient
from src.services.ops import config_service
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.data_sync.unit_runner import run_parallel_pool
from src.services.market.market_backfill_service import (
    DATASET_MIN_ROWS,
    DATASET_TABLE,
    _WRITER,
    _fetch_dataset,
    sync_trade_calendar,
)


DATA_HISTORY_DATASETS = ("daily", "daily_basic", "adj_factors")
DATA_HISTORY_TASK_GROUP_PREFIX = "data-history"


def prepare_data_history_units(
    *,
    dataset: str,
    start_date: date,
    end_date: date,
    task_run_id: int | None = None,
) -> dict[str, Any]:
    dataset = _validate_dataset(dataset)
    missing_dates = missing_trade_dates(dataset=dataset, start_date=start_date, end_date=end_date)
    units = [
        {
            "dataset": dataset,
            "provider": "tushare",
            "entity_type": "trade_date",
            "entity_id": trade_date.isoformat(),
            "window_start": trade_date,
            "window_end": trade_date,
            "idempotency_key": f"data-history:{dataset}:{trade_date.strftime('%Y%m%d')}",
            "metadata": {"source": f"tushare:{_api_name(dataset)}", "table": DATASET_TABLE[dataset]},
        }
        for trade_date in missing_dates
    ]
    return prepare_sync_units(group_key=_group_key(dataset), units=units, task_run_id=task_run_id)


def run_data_history_backfill(
    *,
    dataset: str,
    start_date: date,
    end_date: date,
    max_units: int = 1,
    task_run_id: int | None = None,
    client: TushareClient | None = None,
    workers: int | None = None,
) -> dict[str, Any]:
    dataset = _validate_dataset(dataset)
    prepared = prepare_data_history_units(
        dataset=dataset,
        start_date=start_date,
        end_date=end_date,
        task_run_id=task_run_id,
    )
    api = client or config_service.make_system_tushare_client(timeout=60)
    claimed = claim_sync_units(
        group_key=_group_key(dataset),
        limit=max(1, int(max_units)),
        task_run_id=task_run_id,
    )
    worker_count = min(len(claimed), config_service.get_system_tushare_parallel_workers(workers or 3))
    # 最后清理车(2026-07-09):CONSOLIDATE copy-paste 池遗留 → 并入 run_parallel_pool
    # (≤1 串行/池收集同构·_process_unit 自吞异常·completion 序保持原 append 语义)
    results: list[dict[str, Any]] = run_parallel_pool(
        claimed,
        lambda unit: _process_unit(api=api, dataset=dataset, unit=unit),
        worker_count=worker_count,
        progress_stage=f"data-history-{dataset}",
        result_order="completion",
    )
    return {
        "dataset": dataset,
        "table": DATASET_TABLE[dataset],
        "prepared": prepared,
        "claimed": len(claimed),
        "processed": len(results),
        "ok": sum(1 for item in results if item.get("ok")),
        "failed": sum(1 for item in results if not item.get("ok")),
        "unit_counts": unit_status_counts(_group_key(dataset)),
        "results": results,
    }


def _process_unit(*, api: TushareClient, dataset: str, unit: dict[str, Any]) -> dict[str, Any]:
    unit_id = int(unit["id"])
    trade_date = unit.get("window_start")
    if not isinstance(trade_date, date):
        mark_unit_failed(unit_id, error_code="INVALID_DATE", error_summary="missing trade_date")
        return {"unit_id": unit_id, "ok": False, "error": "missing trade_date"}
    try:
        rows = _fetch_dataset(api, dataset, trade_date)
        written = _WRITER[dataset](trade_date, rows)
        min_rows = int(DATASET_MIN_ROWS.get(dataset, 0) or 0)
        if written < min_rows:
            mark_unit_failed(
                unit_id,
                error_code="LOW_ROW_COUNT",
                error_summary=f"{dataset} {trade_date.isoformat()} returned {written} rows < {min_rows}",
                metadata={"trade_date": trade_date.isoformat(), "rows_fetched": len(rows), "rows_written": written},
            )
            return {
                "unit_id": unit_id,
                "dataset": dataset,
                "trade_date": trade_date.isoformat(),
                "rows_fetched": len(rows),
                "rows_written": written,
                "ok": False,
                "error": "LOW_ROW_COUNT",
            }
        mark_unit_ok(
            unit_id,
            rows_fetched=len(rows),
            rows_written=written,
            metadata={"trade_date": trade_date.isoformat(), "table": DATASET_TABLE[dataset]},
        )
        return {
            "unit_id": unit_id,
            "dataset": dataset,
            "trade_date": trade_date.isoformat(),
            "rows_fetched": len(rows),
            "rows_written": written,
            "ok": True,
        }
    except Exception as exc:  # noqa: BLE001 - checkpoint unit records failure and continues
        mark_unit_failed(
            unit_id,
            error_code=exc.__class__.__name__[:80],
            error_summary=str(exc)[:1000],
            metadata={"trade_date": trade_date.isoformat(), "table": DATASET_TABLE[dataset]},
        )
        return {
            "unit_id": unit_id,
            "dataset": dataset,
            "trade_date": trade_date.isoformat(),
            "ok": False,
            "error": str(exc)[:300],
        }


def missing_trade_dates(*, dataset: str, start_date: date, end_date: date) -> list[date]:
    dataset = _validate_dataset(dataset)
    open_dates = _open_trade_dates(start_date=start_date, end_date=end_date)
    if not open_dates:
        return []
    table = DATASET_TABLE[dataset]
    rows = fetch_all(
        f"""
        SELECT trade_date
        FROM {table}
        WHERE trade_date BETWEEN :start_date AND :end_date
        GROUP BY trade_date
        HAVING COUNT(*) > 0
        """,
        {"start_date": start_date, "end_date": end_date},
    )
    present = {row["trade_date"] for row in rows if isinstance(row.get("trade_date"), date)}
    return [trade_date for trade_date in open_dates if trade_date not in present]


def _open_trade_dates(*, start_date: date, end_date: date) -> list[date]:
    sync_trade_calendar(start_date, end_date, exchange="SSE")
    rows = fetch_all(
        """
        SELECT cal_date
        FROM trade_calendar
        WHERE exchange = 'SSE'
          AND cal_date BETWEEN :start_date AND :end_date
          AND is_open = 1
        ORDER BY cal_date
        """,
        {"start_date": start_date, "end_date": end_date},
    )
    return [row["cal_date"] for row in rows if isinstance(row.get("cal_date"), date)]


def _group_key(dataset: str) -> str:
    return f"{DATA_HISTORY_TASK_GROUP_PREFIX}:{_validate_dataset(dataset)}"


def _api_name(dataset: str) -> str:
    return "adj_factor" if dataset == "adj_factors" else dataset


def _validate_dataset(dataset: str) -> str:
    normalized = str(dataset or "").strip()
    if normalized not in DATA_HISTORY_DATASETS:
        raise ValueError(f"unsupported data history dataset: {dataset}")
    return normalized
