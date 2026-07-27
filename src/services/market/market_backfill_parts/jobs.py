"""trade calendar + sync job/progress 表 helpers（GFS-R1 拆分，逐字搬自 market_backfill_service）。"""
from __future__ import annotations

from src.services.market.market_backfill_parts.common import *  # noqa: F401,F403
from src.services.account.attribution_input_version_service import (
    TRADE_CALENDAR_DOMAIN,
    finalize_input_generation_in_session,
)


# ----- trade calendar -------------------------------------------------------

def sync_trade_calendar(start_date: date, end_date: date, exchange: str = "SSE") -> dict[str, Any]:
    client = config_service.make_system_tushare_client()
    rows = client.trade_cal(exchange=exchange, start_date=start_date, end_date=end_date)
    payload = []
    for r in rows:
        cd = _to_date(r.get("cal_date"))
        if cd is None:
            continue
        pre = _to_date(r.get("pretrade_date"))
        payload.append({"exchange": exchange, "cal_date": cd, "is_open": int(r.get("is_open") or 0), "pretrade_date": pre})
    with session_scope() as session:
        session.execute(
            text(
                """
                DELETE FROM trade_calendar
                WHERE exchange = :exchange AND cal_date BETWEEN :start_date AND :end_date
                """
            ),
            {"exchange": exchange, "start_date": start_date, "end_date": end_date},
        )
        if payload:
            session.execute(
                text(
                    """
                    INSERT INTO trade_calendar (exchange, cal_date, is_open, pretrade_date)
                    VALUES (:exchange, :cal_date, :is_open, :pretrade_date)
                    """
                ),
                payload,
            )
        finalize_input_generation_in_session(
            session,
            domain=TRADE_CALENDAR_DOMAIN,
            data_as_of=end_date,
        )
    n = len(payload)
    return {"exchange": exchange, "start_date": start_date, "end_date": end_date, "rows": n}


def _list_trade_dates(start: date, end: date, exchange: str = "SSE") -> list[date]:
    rows = fetch_all_dict(
        "SELECT cal_date FROM trade_calendar WHERE exchange = ? AND cal_date BETWEEN ? AND ? AND is_open = 1 ORDER BY cal_date",
        [exchange, start, end],
    )
    if not rows:
        sync_trade_calendar(start, end, exchange)
        rows = fetch_all_dict(
            "SELECT cal_date FROM trade_calendar WHERE exchange = ? AND cal_date BETWEEN ? AND ? AND is_open = 1 ORDER BY cal_date",
            [exchange, start, end],
        )
    return [r["cal_date"] for r in rows if r.get("cal_date")]


# ----- progress / job table helpers -----------------------------------------

def _mark_progress(dataset: str, trade_date: date, status: str, rows: int, err: str | None) -> None:
    """更新 data_sync_progress。"""
    pg_execute(
        """
    INSERT INTO data_sync_progress (dataset, trade_date, status, rows_synced, error_message, updated_at)
    VALUES (:dataset, :trade_date, :status, :rows_synced, :error_message, :updated_at)
    ON CONFLICT (dataset, trade_date) DO UPDATE SET
        status = EXCLUDED.status,
        rows_synced = EXCLUDED.rows_synced,
        error_message = EXCLUDED.error_message,
        updated_at = EXCLUDED.updated_at
    """,
        {
            "dataset": dataset,
            "trade_date": trade_date,
            "status": status,
            "rows_synced": rows,
            "error_message": err,
            "updated_at": datetime.now(),
        },
    )


def _ok_trade_dates(dataset: str) -> set[date]:
    rows = fetch_all_dict(
        "SELECT trade_date FROM data_sync_progress WHERE dataset = ? AND status = 'OK'",
        [dataset],
    )
    return {r["trade_date"] for r in rows if r.get("trade_date")}


def _create_job(job_type: str, datasets: list[str], start: date, end: date) -> int:
    row = fetch_one_returning(
        """
    INSERT INTO sync_jobs (job_type, datasets, start_date, end_date, status, started_at)
    VALUES (:job_type, :datasets, :start_date, :end_date, 'RUNNING', :started_at)
    RETURNING id
    """,
        {"job_type": job_type, "datasets": ",".join(datasets), "start_date": start, "end_date": end, "started_at": datetime.now()},
    )
    return int((row or {})["id"])


def _update_job(job_id: int, **fields: Any) -> None:
    if not fields:
        return
    safe_fields = require_columns("sync_jobs", fields.keys())
    params = {k: fields[k] for k in safe_fields}
    params["job_id"] = job_id
    cols = ", ".join(f"{k} = :{k}" for k in safe_fields)
    pg_execute(f"UPDATE sync_jobs SET {cols} WHERE id = :job_id", params)


def _job_cancelled(job_id: int) -> bool:
    row = fetch_one_dict("SELECT status FROM sync_jobs WHERE id = ?", [job_id])
    return bool(row and row.get("status") == "CANCELLED")


def get_job(job_id: int) -> dict[str, Any] | None:
    return fetch_one_dict("SELECT * FROM sync_jobs WHERE id = ?", [job_id])


def list_jobs(limit: int = 20) -> list[dict[str, Any]]:
    return fetch_all_dict("SELECT * FROM sync_jobs ORDER BY id DESC LIMIT ?", [int(limit)])


def cancel_job(job_id: int) -> dict[str, Any]:
    pg_execute(
        "UPDATE sync_jobs SET status = 'CANCELLED', finished_at = :finished_at WHERE id = :job_id AND status = 'RUNNING'",
        {"finished_at": datetime.now(), "job_id": job_id},
    )
    return {"job_id": job_id, "cancelled": True}


def _running_job() -> dict[str, Any] | None:
    return fetch_one_dict("SELECT * FROM sync_jobs WHERE status = 'RUNNING' ORDER BY id DESC LIMIT 1")


__all__ = [
    "sync_trade_calendar", "_list_trade_dates", "_mark_progress", "_ok_trade_dates",
    "_create_job", "_update_job", "_job_cancelled", "get_job", "list_jobs",
    "cancel_job", "_running_job",
]
