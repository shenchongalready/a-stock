"""并发处理主循环（GFS-R1 拆分，逐字搬自 market_backfill_service）。"""
from __future__ import annotations

from src.services.market.market_backfill_parts.common import *  # noqa: F401,F403
from src.services.market.market_backfill_parts.jobs import *  # noqa: F401,F403
from src.services.market.market_backfill_parts.writers import *  # noqa: F401,F403


# ----- main run loop (concurrent) -------------------------------------------

def _process_one(client: TushareClient, ds: str, d: date) -> tuple[str, date, str, int, str | None]:
    """worker thread: fetch + write a single (dataset, trade_date).

    fetch 阶段不持 DB 锁（网络 IO，可真并发）；
    写入阶段才进入 RLock 串行，避免事务交叉。
    """
    try:
        _mark_progress(ds, d, "RUNNING", 0, None)
        rows = _fetch_dataset(client, ds, d)  # ← 网络 IO，不持锁
        n = _WRITER[ds](d, rows)
        # 重要：rows=0 也算 SUSPECT（接口未发布或抽风），不能标 OK
        min_rows = DATASET_MIN_ROWS.get(ds, 0)
        if n == 0 or n < min_rows:
            err = (
                f"接口返回 {n} 行（< 阈值 {min_rows}），可能盘后数据未发布或接口抽风。"
                "下次任务会自动重拉，不算成功。"
            )
            _mark_progress(ds, d, "SUSPECT", n, err)
            logger.warning("backfill suspect dataset=%s date=%s rows=%s < %s", ds, d, n, min_rows)
            return (ds, d, "SUSPECT", n, err)
        _mark_progress(ds, d, "OK", n, None)
        return (ds, d, "OK", n, None)
    except IncompleteMarketSnapshotError as exc:
        err = str(exc)[:300]
        _mark_progress(ds, d, "SUSPECT", exc.row_count, err)
        logger.warning(
            "backfill suspect dataset=%s date=%s rows=%s < %s",
            ds,
            d,
            exc.row_count,
            exc.minimum_rows,
        )
        return (ds, d, "SUSPECT", exc.row_count, err)
    except TushareCooldownError as exc:
        err = str(exc)[:300]
        _mark_progress(ds, d, "FAIL", 0, f"COOLDOWN: {err}")
        return (ds, d, "COOLDOWN", 0, err)
    except Exception as exc:  # noqa: BLE001
        err = str(exc)[:300]
        _mark_progress(ds, d, "FAIL", 0, err)
        logger.warning("backfill failed dataset=%s date=%s err=%s", ds, d, err)
        return (ds, d, "FAIL", 0, err)


def _run_loop_body(
    job_id: int,
    datasets: list[str],
    trade_dates: list[date],
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> None:
    """按交易日推进；每个 (ds, day) 完成立即刷新 job 进度，前端 5s 轮询能看到流畅推进。

    timeout 30s（之前 120s 太长），失败的日期会被标 FAIL，下次任务会重拉。
    """
    client = config_service.make_system_tushare_client(timeout=30)
    total_rows = 0
    done = 0
    fail = 0

    ok_sets = {ds: _ok_trade_dates(ds) for ds in datasets}
    todo_by_day: list[tuple[date, list[str]]] = []
    for d in trade_dates:
        ds_for_day = [ds for ds in datasets if d not in ok_sets.get(ds, set())]
        if ds_for_day:
            todo_by_day.append((d, ds_for_day))

    total_units = sum(len(ds_list) for _, ds_list in todo_by_day)
    _update_job(job_id, total_days=total_units)
    if progress_callback is not None:
        progress_callback(done + fail, total_units, "prepared")

    if total_units == 0:
        _update_job(job_id, status="DONE", finished_at=datetime.now(), done_days=0)
        if progress_callback is not None:
            progress_callback(0, 0, "done")
        return

    cooled_down = False
    cooldown_err = ""
    units = [(d, ds) for d, ds_for_day in todo_by_day for ds in ds_for_day]
    worker_count = _parallel_workers()
    pool = ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix=f"sync-{job_id}")
    try:
        next_index = 0
        futures: dict[Any, tuple[date, str]] = {}

        def submit_more() -> None:
            nonlocal next_index
            while next_index < len(units) and len(futures) < worker_count:
                d, ds = units[next_index]
                next_index += 1
                futures[pool.submit(_process_one, client, ds, d)] = (d, ds)

        submit_more()
        while futures:
            if (cancel_check is not None and cancel_check()) or _job_cancelled(job_id):
                pool.shutdown(wait=False, cancel_futures=True)
                _update_job(job_id, status="CANCELLED", finished_at=datetime.now())
                logger.info("backfill job %s cancelled", job_id)
                return
            try:
                done_iter = as_completed(list(futures), timeout=1.0)
                fut = next(done_iter)
            except TimeoutError:
                continue
            futures.pop(fut, None)
            _ds, _d, status, n, err = fut.result()
            if status == "OK":
                total_rows += n
                done += 1
            elif status == "COOLDOWN":
                fail += 1
                cooled_down = True
                cooldown_err = err or ""
            else:
                fail += 1
            # 每个单元完成立即更新一次进度，前端 5s 轮询体验更流畅
            _update_job(job_id, done_days=done, fail_days=fail, total_rows=total_rows)
            if progress_callback is not None:
                progress_callback(done + fail, total_units, f"{_d} {_ds} {status}")
            if cooled_down:
                pool.shutdown(wait=False, cancel_futures=True)
                _update_job(
                    job_id,
                    status="FAILED",
                    error_message=f"被中转站冷却（3-10 分钟），任务自动停止：{cooldown_err}",
                    finished_at=datetime.now(),
                )
                return
            submit_more()
    finally:
        pool.shutdown(wait=True)

    terminal_status = "FAILED" if fail else "DONE"
    terminal_fields: dict[str, Any] = {
        "done_days": done,
        "fail_days": fail,
        "total_rows": total_rows,
        "status": terminal_status,
        "finished_at": datetime.now(),
    }
    if fail:
        terminal_fields["error_message"] = f"{fail} of {total_units} sync units failed"
    _update_job(
        job_id,
        **terminal_fields,
    )
    logger.info(
        "backfill job %s finished status=%s done=%d fail=%d rows=%d",
        job_id,
        terminal_status,
        done,
        fail,
        total_rows,
    )


def _run_loop(
    job_id: int,
    datasets: list[str],
    trade_dates: list[date],
    *,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> None:
    """Run one sync job and terminalize every escaping exception."""
    try:
        _run_loop_body(
            job_id,
            datasets,
            trade_dates,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
        )
    except Exception as exc:
        try:
            _update_job(
                job_id,
                status="FAILED",
                error_message=str(exc)[:300] or type(exc).__name__,
                finished_at=datetime.now(),
            )
        except Exception:  # noqa: BLE001
            logger.exception("failed to terminalize market sync job id=%s", job_id)
        raise


__all__ = ["_process_one", "_run_loop"]
