"""全市场行情回填 / 增量同步服务。

设计要点：
- 按交易日维度调用 Tushare（daily / daily_basic / fund_daily），一次拉一整天 5000+ 标的。
- 同日 N 数据集并发（ThreadPoolExecutor，共享同一限速器），约 3 倍提速。
- 断点续传：data_sync_progress 表记录每个 (dataset, trade_date) 的 OK/FAIL。
- 限速：TushareClient 内置令牌桶（默认 180/min），并发不会超额。
- 幂等：DELETE + INSERT，可重复跑。
- 批量写入：PostgreSQL/Timescale 幂等 replace。
- 沉默丢数兜底：行数 < 阈值即标 SUSPECT。
- 启动自愈：reconcile_stale_runs 把上次 RUNNING 全标 FAILED。

CONSOLIDATE T2-SLIMMING GFS-R1：内部 helpers 拆到 `market_backfill_parts/`（common /
jobs / writers / runner，行为逐字等价、零逻辑改），经 `from ... import *` 在本模块再导出。
公共 API（start/run/health/repair/reconcile/cleanup）+ `_dataset_actual_counts` 仍**定义在
本模块**——它们引用上述 helpers 走本模块 globals，既保留原路径，又保留测试对
`market_backfill_service.{_run_loop,_create_job,_running_job,_list_trade_dates,pg_fetch_all,…}`
的 monkeypatch 拦截语义（patch seam 不破）。调用方/测试 import 零改。
"""
from __future__ import annotations

from src.services.market.market_backfill_parts.common import *  # noqa: F401,F403
from src.services.market.market_backfill_parts.jobs import *  # noqa: F401,F403
from src.services.market.market_backfill_parts.writers import *  # noqa: F401,F403
from src.services.market.market_backfill_parts.runner import *  # noqa: F401,F403
from src.infrastructure.tushare_client import MarketSyncPreconditionError


# ----- public API -----------------------------------------------------------

MARKET_SYNC_JOB_STALE_AFTER = timedelta(hours=24)


def _parse_started_at(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _running_job_with_stale_recovery() -> dict[str, Any] | None:
    """Return the active sync job after failing closed stale RUNNING rows."""
    while running := _running_job():
        started_at = _parse_started_at(running.get("started_at"))
        if started_at is None:
            return running
        now = datetime.now(tz=started_at.tzinfo) if started_at.tzinfo is not None else datetime.now()
        cutoff = now - MARKET_SYNC_JOB_STALE_AFTER
        if started_at > cutoff:
            return running
        job_id = running.get("id")
        if job_id is None:
            return running
        note = "stale-running-reclaimed-before-new-sync"
        updated = pg_execute(
            """
            UPDATE sync_jobs
            SET status = 'FAILED', error_message = :error_message, finished_at = :finished_at
            WHERE id = :job_id AND status = 'RUNNING' AND started_at <= :cutoff
            """,
            {
                "error_message": note,
                "finished_at": now,
                "job_id": int(job_id),
                "cutoff": cutoff,
            },
        )
        if not updated:
            continue
        logger.warning("reclaimed stale market sync job id=%s started_at=%s", job_id, started_at)
    return None


def _ensure_market_sync_preconditions(*, missing_message: str, running_message: str) -> None:
    if not config_service.is_system_tushare_configured():
        raise MarketSyncPreconditionError(missing_message)
    if _running_job_with_stale_recovery():
        raise MarketSyncPreconditionError(running_message)

def _validate_datasets(datasets: Iterable[str] | None) -> list[str]:
    if not datasets:
        return list(DATASETS)
    seen: list[str] = []
    for d in datasets:
        if d not in DATASET_TABLE:
            raise ValueError(f"unknown dataset: {d}")
        if d not in seen:
            seen.append(d)
    return seen


def start_backfill(years: int = 3, end_date: date | None = None, datasets: Iterable[str] | None = None) -> dict[str, Any]:
    _ensure_market_sync_preconditions(
        missing_message="Tushare missing; configure it in admin settings",
        running_message="another sync job is running; cancel it first",
    )
    ds_list = _validate_datasets(datasets)
    resolved_years = int(years or getattr(settings, "market_backfill_years", 3) or 3)
    end = end_date or date.today()
    start = end - timedelta(days=resolved_years * 366)
    cal = _list_trade_dates(start, end)
    if not cal:
        raise TushareClientError("empty trade calendar")
    job_id = _create_job("backfill", ds_list, cal[0], cal[-1])
    threading.Thread(target=_run_loop, args=(job_id, ds_list, cal), daemon=True, name=f"sync-job-{job_id}").start()
    runtime = config_service.get_system_tushare_runtime_config()
    rpm = max(int(runtime.get("rate_per_minute") or getattr(settings, "tushare_rate_per_minute", 180)), 1)
    workers = _parallel_workers()
    est_calls = len(cal) * len(ds_list)
    return {
        "job_id": job_id,
        "datasets": ds_list,
        "start_date": cal[0],
        "end_date": cal[-1],
        "trade_days": len(cal),
        "estimated_calls": est_calls,
        "rate_per_minute": rpm,
        "parallel_workers": workers,
        "estimated_minutes": max(1, est_calls // rpm + (1 if est_calls % rpm else 0)),
        "note": "async; unified Tushare parallel workers; OK dates auto-skipped",
    }


def run_backfill_sync(
    years: int | None = None,
    end_date: date | None = None,
    datasets: Iterable[str] | None = None,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    _ensure_market_sync_preconditions(
        missing_message="Tushare missing; configure it in admin settings",
        running_message="another sync job is running; cancel it first",
    )
    ds_list = _validate_datasets(datasets)
    resolved_years = int(years or getattr(settings, "market_backfill_years", 3) or 3)
    end = end_date or date.today()
    start = end - timedelta(days=resolved_years * 366)
    cal = _list_trade_dates(start, end)
    if not cal:
        raise TushareClientError("empty trade calendar")
    job_id = _create_job("backfill", ds_list, cal[0], cal[-1])
    _run_loop(
        job_id,
        ds_list,
        cal,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )
    runtime = config_service.get_system_tushare_runtime_config()
    rpm = max(int(runtime.get("rate_per_minute") or getattr(settings, "tushare_rate_per_minute", 180)), 1)
    workers = _parallel_workers()
    est_calls = len(cal) * len(ds_list)
    return {
        "job_id": job_id,
        "datasets": ds_list,
        "years": resolved_years,
        "start_date": cal[0],
        "end_date": cal[-1],
        "trade_days": len(cal),
        "estimated_calls": est_calls,
        "rate_per_minute": rpm,
        "parallel_workers": workers,
        "estimated_minutes": max(1, est_calls // rpm + (1 if est_calls % rpm else 0)),
        "sync_job": get_job(job_id) or {},
        "note": "backfill finished",
    }


def start_incremental(
    days_back: int = 7,
    datasets: Iterable[str] | None = None,
    end_date: date | None = None,
) -> dict[str, Any]:
    _ensure_market_sync_preconditions(
        missing_message="Tushare missing",
        running_message="another sync job is running",
    )
    ds_list = _validate_datasets(datasets)
    end = end_date or date.today()
    start = end - timedelta(days=max(int(days_back), 1))
    cal = _list_trade_dates(start, end)
    if not cal:
        return {"job_id": None, "trade_days": 0, "note": "no trade days in range"}
    job_id = _create_job("incremental", ds_list, cal[0], cal[-1])
    threading.Thread(target=_run_loop, args=(job_id, ds_list, cal), daemon=True, name=f"sync-job-{job_id}").start()
    return {
        "job_id": job_id,
        "datasets": ds_list,
        "start_date": cal[0],
        "end_date": cal[-1],
        "trade_days": len(cal),
        "note": "incremental started",
    }


def run_incremental_sync(
    days_back: int = 7,
    datasets: Iterable[str] | None = None,
    end_date: date | None = None,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    _ensure_market_sync_preconditions(
        missing_message="Tushare missing",
        running_message="another sync job is running",
    )
    ds_list = _validate_datasets(datasets)
    end = end_date or date.today()
    start = end - timedelta(days=max(int(days_back), 1))
    cal = _list_trade_dates(start, end)
    if not cal:
        return {"job_id": None, "trade_days": 0, "note": "no trade days in range"}
    job_id = _create_job("incremental", ds_list, cal[0], cal[-1])
    _run_loop(
        job_id,
        ds_list,
        cal,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )
    record = get_job(job_id) or {}
    return {
        "job_id": job_id,
        "datasets": ds_list,
        "start_date": cal[0],
        "end_date": cal[-1],
        "trade_days": len(cal),
        "sync_job": record,
        "note": "incremental finished",
    }


def run_repair_sync(
    start_date: date | None = None,
    end_date: date | None = None,
    datasets: Iterable[str] | None = None,
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    _ensure_market_sync_preconditions(
        missing_message="Tushare missing",
        running_message="another sync job is running",
    )
    ds_list = _validate_datasets(datasets)
    end = end_date or date.today()
    start = start_date or (end - timedelta(days=366 * 3))
    if progress_callback is not None:
        progress_callback(0, 0, "checking coverage")
    report = health_check(start_date=start, end_date=end, datasets=ds_list)
    bad = report.get("bad_entries", [])
    if not bad:
        return {"job_id": None, "to_repair": 0, "note": "data healthy"}
    with session_scope() as session:
        for entry in bad:
            session.execute(
                text("UPDATE data_sync_progress SET status = 'PENDING' WHERE dataset = :dataset AND trade_date = :trade_date"),
                {"dataset": entry["dataset"], "trade_date": entry["trade_date"]},
            )
    cal = sorted({entry["trade_date"] for entry in bad})
    job_id = _create_job("repair", ds_list, cal[0], cal[-1])
    _run_loop(
        job_id,
        ds_list,
        cal,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )
    return {
        "job_id": job_id,
        "datasets": ds_list,
        "start_date": cal[0],
        "end_date": cal[-1],
        "trade_days": len(cal),
        "to_repair": len(bad),
        "sync_job": get_job(job_id) or {},
        "note": "repair finished",
    }


# ----- coverage / health / reconcile ----------------------------------------

def health_check(
    start_date: date | None = None,
    end_date: date | None = None,
    datasets: Iterable[str] | None = None,
) -> dict[str, Any]:
    ds_list = _validate_datasets(datasets)
    end = end_date or date.today()
    start = start_date or (end - timedelta(days=366 * 3))
    cal = _list_trade_dates(start, end)
    summary = {ds: {"ok": 0, "missing": 0, "suspect": 0, "fail": 0} for ds in ds_list}
    bad: list[dict[str, Any]] = []
    if not cal:
        return {
            "start_date": start, "end_date": end, "trade_days": 0,
            "datasets": ds_list, "summary": summary,
            "bad_entries": [], "bad_count": 0, "is_healthy": True,
        }
    progress_rows = fetch_all_dict(
        "SELECT dataset, trade_date, status, rows_synced, error_message FROM data_sync_progress WHERE trade_date BETWEEN ? AND ?",
        [cal[0], cal[-1]],
    )
    prog_map: dict[tuple[str, date], dict[str, Any]] = {(r["dataset"], r["trade_date"]): r for r in progress_rows}

    actuals = _dataset_actual_counts(ds_list, start=cal[0], end=cal[-1])

    for d in cal:
        for ds in ds_list:
            actual = actuals.get((ds, d), 0)
            min_rows = DATASET_MIN_ROWS.get(ds, 0)
            prog = prog_map.get((ds, d))
            prog_status = prog["status"] if prog else None
            err_msg = prog.get("error_message") if prog else None
            if prog_status == "OK" and actual >= min_rows:
                summary[ds]["ok"] += 1
                continue
            if prog_status in (None, "PENDING", "RUNNING") and actual == 0:
                kind = "missing"
                summary[ds]["missing"] += 1
            elif actual < min_rows and prog_status != "FAIL":
                kind = "suspect"
                summary[ds]["suspect"] += 1
            else:
                kind = "fail"
                summary[ds]["fail"] += 1
            bad.append({
                "dataset": ds,
                "trade_date": d,
                "kind": kind,
                "actual_rows": actual,
                "expected_min": min_rows,
                "progress_status": prog_status,
                "error_message": err_msg,
            })
    return {
        "start_date": start, "end_date": end, "trade_days": len(cal),
        "datasets": ds_list, "summary": summary,
        "bad_entries": bad, "bad_count": len(bad), "is_healthy": not bad,
    }


def _dataset_actual_counts(datasets: Iterable[str], *, start: date, end: date) -> dict[tuple[str, date], int]:
    selects: list[str] = []
    params: dict[str, Any] = {"start": start, "end": end}
    for ds in datasets:
        table = DATASET_TABLE.get(ds)
        if not table:
            continue
        table = require_table(table, allowed=DATASET_TABLE.values())
        param = f"dataset_{len(selects)}"
        params[param] = ds
        selects.append(
            f"""
            SELECT :{param} AS dataset, trade_date, COUNT(*) AS n
            FROM {table}
            WHERE trade_date BETWEEN :start AND :end
            GROUP BY trade_date
            """
        )
    if not selects:
        return {}
    rows = pg_fetch_all(" UNION ALL ".join(selects), params)
    return {(str(row["dataset"]), row["trade_date"]): int(row["n"]) for row in rows}


def reconcile_stale_runs() -> dict[str, int]:
    """Startup self-heal: turn all RUNNING progress/jobs into FAILED."""
    now = datetime.now()
    note = "reclaimed-on-startup"
    with session_scope() as session:
        p_rows = len(session.execute(
            text(
                """
            UPDATE data_sync_progress
            SET status = 'FAIL', error_message = :error_message, updated_at = :updated_at
            WHERE status = 'RUNNING'
            RETURNING 1
            """,
            ),
            {"error_message": note, "updated_at": now},
        ).fetchall())
        j_rows = len(session.execute(
            text(
                """
            UPDATE sync_jobs
            SET status = 'FAILED', error_message = :error_message, finished_at = :finished_at
            WHERE status = 'RUNNING'
            RETURNING 1
            """,
            ),
            {"error_message": note, "finished_at": now},
        ).fetchall())
    logger.info("reconcile_stale_runs: progress=%s jobs=%s", p_rows, j_rows)
    return {"progress_reclaimed": p_rows, "jobs_reclaimed": j_rows}


def cleanup_orphan_data() -> dict[str, int]:
    """Dangerous: drop rows in data tables whose progress is not OK."""
    out: dict[str, int] = {}
    with session_scope() as session:
        for ds in DATASETS:
            table = DATASET_TABLE[ds]
            r = session.execute(
                text(
                    f"""
                DELETE FROM {table}
                WHERE trade_date NOT IN (
                    SELECT trade_date FROM data_sync_progress
                    WHERE dataset = :dataset AND status = 'OK'
                )
                """,
                ),
                {"dataset": ds},
            )
            out[table] = int(getattr(r, "rowcount", 0) or 0)
    return out
