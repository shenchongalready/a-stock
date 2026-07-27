from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable

from src.infrastructure.postgres import fetch_all
from src.infrastructure.tushare_client import TushareClient
from src.repositories.fundamental_store import FundamentalStore
from src.services.ops import config_service
from src.services.data_sync.data_sync_unit_service import (
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    requeue_failed_units,
    unit_status_counts,
)
from src.services.data_sync.unit_runner import run_unit_claim_loop

ANN_WINDOW_START = date(2021, 1, 1)
ANN_WINDOW_END = date(2023, 8, 31)
TARGET_PERIOD_START = date(2021, 1, 1)
TARGET_PERIOD_END = date(2023, 3, 31)
FUNDAMENTAL_GAP_GROUP_KEY = "fundamental-gap:2021-01-01:2023-03-31:A-v1"
FUNDAMENTAL_GAP_DATASETS = ("income_statements", "balance_sheets", "cashflow_statements", "financial_indicators")

_STORE = FundamentalStore()


def prepare_fundamental_gap_backfill(*, task_run_id: int | None = None) -> dict[str, Any]:
    codes = _target_codes()
    units: list[dict[str, Any]] = []
    for code in codes:
        for dataset in FUNDAMENTAL_GAP_DATASETS:
            units.append(
                {
                    "dataset": dataset,
                    "provider": "tushare",
                    "entity_type": "stock",
                    "entity_id": code,
                    "window_start": ANN_WINDOW_START,
                    "window_end": ANN_WINDOW_END,
                    "max_attempts": 3,
                    "idempotency_key": f"{FUNDAMENTAL_GAP_GROUP_KEY}:{dataset}:{code}:ann20210101-20230831:period20210101-20230331:updateflag1",
                    "metadata": {
                        "plan": "DATA-FUNDAMENTAL-BACKFILL-001 FB-1",
                        "target_period_start": TARGET_PERIOD_START.isoformat(),
                        "target_period_end": TARGET_PERIOD_END.isoformat(),
                        "restatement_vintage": "final_or_currently_available_version; source does not expose revision-level vintage",
                        "update_flag_rule": "prefer update_flag=1 for same ts_code/end_date",
                    },
                }
    )
    prepared = prepare_sync_units(group_key=FUNDAMENTAL_GAP_GROUP_KEY, units=units, task_run_id=task_run_id)
    requeued = requeue_failed_units(
        group_key=FUNDAMENTAL_GAP_GROUP_KEY,
        error_codes=("TushareCooldownError",),
        extra_attempts=3,
        reason="Tushare cooldown is retryable after client backoff rollout",
    )
    return {
        "group_key": FUNDAMENTAL_GAP_GROUP_KEY,
        "target_count": len(codes),
        "planned_units": len(units),
        "prepared": prepared,
        "requeued_retryable_failed_units": requeued,
    }


def run_fundamental_gap_backfill(
    *,
    workers: int | None = None,
    max_units: int | None = None,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    # Thin shell over the shared run_unit_claim_loop orchestrator (CONSOLIDATE-001 P3c).
    # Gap-specific pieces stay here (injected): prepare/requeue, the self-marking run_one,
    # GROUP_KEY, worker_count, the worker_count*2 fill ceiling, max_units truncation, the
    # _emit_progress wiring, and the summary keys + cancelled derivation. The claim-into-pool
    # mechanics (reclaim → fill_queue(claim by needed) → ThreadPool → single-pop) move into
    # run_unit_claim_loop verbatim.
    prepared = prepare_fundamental_gap_backfill(task_run_id=task_run_id)
    worker_count = _worker_count(workers)

    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        try:
            entry = _process_unit(unit)
            mark_unit_ok(
                int(unit["id"]),
                rows_fetched=int(entry["rows_fetched"]),
                rows_written=int(entry["rows_written"]),
                metadata={"result": entry},
            )
        except Exception as exc:  # noqa: BLE001 - unit failure is checkpointed and retried.
            entry = {
                "ok": False,
                "unit_id": int(unit["id"]),
                "dataset": unit.get("dataset"),
                "ts_code": unit.get("entity_id"),
                "error": str(exc)[:500],
            }
            mark_unit_failed(
                int(unit["id"]),
                error_code=type(exc).__name__,
                error_summary=str(exc)[:1000],
                metadata={"result": entry},
            )
        return entry

    outcome = run_unit_claim_loop(
        group_key=FUNDAMENTAL_GAP_GROUP_KEY,
        run_one=run_one,
        worker_count=worker_count,
        reclaim="initial",
        reclaim_stale_minutes=60,
        marking="per_unit",
        rounds="until_drained",
        capacity=worker_count * 2,
        total_limit=int(max_units) if max_units is not None else None,
        cancel_check=cancel_check,
        progress_emit=(lambda stage: _emit_progress(progress_callback, stage)) if progress_callback else None,
        progress_prepared="fundamental gap units prepared",
        progress_running="fundamental gap units running",
        progress_finished="fundamental gap units finished",
        progress_every=max(worker_count, 8),
        task_run_id=task_run_id,
        thread_name_prefix="fundamental-gap",
    )
    counts = outcome.counts
    return {
        **prepared,
        "reclaimed_stale_units": outcome.reclaimed,
        "parallel_workers": worker_count,
        "processed_this_run": outcome.processed_this_run,
        "unit_status_counts": counts,
        "cancelled": outcome.cancelled or bool(counts.get("PENDING", 0) or counts.get("RUNNING", 0)),
        "failed": [item for item in outcome.results if not item.get("ok")][:50],
    }


def fundamental_gap_backfill_status() -> dict[str, Any]:
    return {"group_key": FUNDAMENTAL_GAP_GROUP_KEY, "unit_status_counts": unit_status_counts(FUNDAMENTAL_GAP_GROUP_KEY)}


def _target_codes() -> list[str]:
    rows = fetch_all(
        """
        SELECT DISTINCT ts_code
        FROM ts_daily_quotes
        WHERE trade_date BETWEEN :start_date AND :end_date
          AND ts_code ~ '^[0-9]{6}\\.(SH|SZ|BJ)$'
        ORDER BY ts_code
        """,
        {"start_date": TARGET_PERIOD_START, "end_date": TARGET_PERIOD_END},
    )
    return [str(row["ts_code"]).upper() for row in rows]


def _worker_count(workers: int | None) -> int:
    value = workers if workers is not None else config_service.get_system_tushare_parallel_workers()
    return max(1, min(int(value or 1), 16))


def _process_unit(unit: dict[str, Any]) -> dict[str, Any]:
    dataset = str(unit.get("dataset") or "")
    code = str(unit.get("entity_id") or "").upper()
    client = config_service.make_system_tushare_client(timeout=60)
    rows = _fetch_rows(client, dataset, code)
    filtered = _filter_and_select(rows)
    payload = [_payload(dataset, row) for row in filtered]
    written = _upsert(dataset, payload)
    duplicates = len(rows) - len(filtered)
    return {
        "ok": True,
        "dataset": dataset,
        "ts_code": code,
        "rows_fetched": len(rows),
        "rows_selected": len(filtered),
        "rows_written": written,
        "duplicate_or_filtered_rows": duplicates,
        "restatement_vintage": "final_or_currently_available_version",
        "update_flag_rule": "prefer update_flag=1",
    }


def _fetch_rows(client: TushareClient, dataset: str, code: str) -> list[dict[str, Any]]:
    if dataset == "income_statements":
        return client.get_income(code, ANN_WINDOW_START, ANN_WINDOW_END)
    if dataset == "balance_sheets":
        return client.get_balance_sheet(code, ANN_WINDOW_START, ANN_WINDOW_END)
    if dataset == "cashflow_statements":
        return client.get_cashflow(code, ANN_WINDOW_START, ANN_WINDOW_END)
    if dataset == "financial_indicators":
        return client.get_financial_indicator(code, ANN_WINDOW_START, ANN_WINDOW_END)
    raise ValueError(f"unsupported dataset: {dataset}")


def _filter_and_select(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, date, date, str], list[dict[str, Any]]] = {}
    for row in rows:
        end_date = _date(row.get("end_date"))
        ann_date = _date(row.get("ann_date"))
        code = str(row.get("ts_code") or "").upper()
        if not code or end_date is None or ann_date is None:
            continue
        if not (TARGET_PERIOD_START <= end_date <= TARGET_PERIOD_END):
            continue
        ann_date = _date(row.get("ann_date"))
        report_type = str(row.get("report_type") or "")
        if ann_date is None:
            continue
        grouped.setdefault((code, end_date, ann_date, report_type), []).append(row)
    selected: list[dict[str, Any]] = []
    for candidates in grouped.values():
        selected.append(max(candidates, key=_selection_key))
    return sorted(selected, key=lambda row: (str(row.get("ts_code")), str(row.get("end_date"))))


def _selection_key(row: dict[str, Any]) -> tuple[int, int, str]:
    update_flag = str(row.get("update_flag") or "")
    completeness = sum(1 for value in row.values() if value not in (None, ""))
    return (1 if update_flag == "1" else 0, completeness, str(row.get("ann_date") or ""))


def _payload(dataset: str, row: dict[str, Any]) -> dict[str, Any]:
    base = {
        "ts_code": row.get("ts_code"),
        "end_date": _date(row.get("end_date")),
        "ann_date": _date(row.get("ann_date")),
        "report_type": row.get("report_type"),
        "update_flag": row.get("update_flag"),
    }
    if dataset == "income_statements":
        return {**base, **{key: _decimal(row.get(key)) for key in ("total_revenue", "revenue", "oper_cost", "operate_profit", "total_profit", "n_income", "n_income_attr_p", "sell_exp", "admin_exp")}}
    if dataset == "balance_sheets":
        return {**base, **{key: _decimal(row.get(key)) for key in ("total_assets", "total_liab", "total_hldr_eqy_inc_min_int", "money_cap", "accounts_receiv", "inventories", "total_cur_assets", "total_cur_liab", "undistr_porfit", "surplus_rese", "fix_assets")}}
    if dataset == "cashflow_statements":
        return {**base, **{key: _decimal(row.get(key)) for key in ("n_cashflow_act", "n_cashflow_inv_act", "n_cash_flows_fnc_act", "c_fr_sale_sg", "free_cashflow", "depr_fa_coga_dpba")}}
    return {**base, **{key: _decimal(row.get(key)) for key in ("roe", "grossprofit_margin", "netprofit_margin", "debt_to_assets", "current_ratio", "quick_ratio", "eps", "bps", "ocfps")}}


def _upsert(dataset: str, rows: list[dict[str, Any]]) -> int:
    if dataset == "income_statements":
        return _STORE.upsert_income_statements(rows)
    if dataset == "balance_sheets":
        return _STORE.upsert_balance_sheets(rows)
    if dataset == "cashflow_statements":
        return _STORE.upsert_cashflow_statements(rows)
    if dataset == "financial_indicators":
        return _STORE.upsert_financial_indicators(rows)
    raise ValueError(f"unsupported dataset: {dataset}")


def _date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    text = str(value)
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def _emit_progress(callback: Callable[[int, int, str], None], stage: str) -> None:
    counts = unit_status_counts(FUNDAMENTAL_GAP_GROUP_KEY)
    done = counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0)
    callback(done, sum(counts.values()), stage)
