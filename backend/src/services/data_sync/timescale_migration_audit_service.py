from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text

from src.config.settings import project_relative_path, resolve_project_path
from src.infrastructure.postgres import fetch_all, session_scope
from src.infrastructure.sql_identifiers import require_column, require_table
from src.migrations.db002g_timescale_history import TABLES as HISTORY_TABLES
from src.services.data_sync.timescale_reconciliation_service import TIMESCALE_FACTS, run_timescale_reconciliation


EXPORTABLE_FACTS = {str(fact["target"]): fact for fact in TIMESCALE_FACTS}
HISTORY_BY_TARGET = {str(spec["target"]): key for key, spec in HISTORY_TABLES.items()}


def build_timescale_replay_plan(
    *,
    include_ok: bool = False,
    reconciliation: dict[str, Any] | None = None,
    target_tables: list[str] | None = None,
    mode: str = "exact",
) -> dict[str, Any]:
    reconciliation = reconciliation or run_timescale_reconciliation(
        persist=False,
        target_tables=target_tables,
        mode=mode,
    )
    actions: list[dict[str, Any]] = []
    for check in reconciliation.get("checks") or []:
        target = str(check.get("target_table") or "")
        source = check.get("source_table")
        status = str(check.get("status") or "")
        table_key = HISTORY_BY_TARGET.get(target)
        if status == "ok" and not include_ok:
            continue
        if table_key:
            actions.append(
                {
                    "table_key": table_key,
                    "source_table": source,
                    "target_table": target,
                    "status": status,
                    "reason": "DuckDB replay retired by DB-002H; refill through PostgreSQL/Timescale sync tasks",
                    "replay_supported": False,
                    "dry_run_command": f"python -m src.migrations.db002g_timescale_history --tables {table_key} --dry-run",
                    "execute_command": None,
                }
            )
        elif status != "ok" or include_ok:
            actions.append(
                {
                    "table_key": None,
                    "source_table": source,
                    "target_table": target,
                    "status": status,
                    "reason": _fact_replay_reason(check),
                    "replay_supported": False,
                    "dry_run_command": None,
                    "execute_command": None,
                }
            )
    supported = [item for item in actions if item.get("replay_supported")]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "reconciliation_batch_key": reconciliation.get("batch_key"),
        "status": "ready" if supported or not actions else "manual_required",
        "actions": actions,
        "summary": {
            "actions": len(actions),
            "supported": len(supported),
            "manual": len(actions) - len(supported),
        },
    }


def run_timescale_replay(
    *,
    tables: list[str] | None = None,
    batch_size: int = 50_000,
    limit: int | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    selected = _selected_replay_tables(tables)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dry_run": dry_run,
        "replay": {
            "retired": True,
            "reason": "DuckDB source replay was retired by DB-002H; use provider backfill/sync tasks instead",
            "tables": selected,
            "batch_size": batch_size,
            "limit": limit,
            "synced": 0,
        },
        "post_reconciliation": None,
    }


def run_timescale_diff_report(
    *,
    sample_size: int = 25,
    reconciliation: dict[str, Any] | None = None,
    target_tables: list[str] | None = None,
    mode: str = "exact",
) -> dict[str, Any]:
    sample_size = max(1, min(int(sample_size), 500))
    reconciliation = reconciliation or run_timescale_reconciliation(
        persist=False,
        target_tables=target_tables,
        mode=mode,
    )
    samples = _postgres_sample_rows_batch(reconciliation["checks"], limit=sample_size)
    reports = [
        _target_table_diff(check, sample_rows=samples.get(str(check.get("target_table")), []))
        for check in reconciliation["checks"]
    ]
    status_counts: dict[str, int] = {}
    for report in reports:
        status_counts[report["status"]] = status_counts.get(report["status"], 0) + 1
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sample_size": sample_size,
        "status": "ok" if set(status_counts) <= {"ok"} else "review_required",
        "status_counts": status_counts,
        "reports": reports,
    }


def export_timescale_parquet(
    *,
    table: str,
    start: date | None = None,
    end: date | None = None,
    ts_codes: list[str] | None = None,
    limit: int | None = 100_000,
    chunk_size: int = 50_000,
    output_root: str | Path | None = None,
) -> dict[str, Any]:
    table = str(table)
    if table not in EXPORTABLE_FACTS:
        raise ValueError(f"unsupported Timescale export table: {table}")
    table = require_table(table, allowed=EXPORTABLE_FACTS)
    chunk_size = max(1, min(int(chunk_size), 200_000))
    limit_value = None if limit is None else max(1, int(limit))
    fact = EXPORTABLE_FACTS[table]
    time_column = require_column(table, str(fact["time_column"]))
    entity_column = require_column(table, str(fact["entity_column"]))
    out_dir = _export_directory(table=table, output_root=output_root)
    query, params = _export_query(
        table=table,
        time_column=time_column,
        entity_column=entity_column,
        start=start,
        end=end,
        ts_codes=ts_codes,
        limit=limit_value,
    )

    total_rows = 0
    files: list[dict[str, Any]] = []
    # Keep the session open while streaming chunks; fetch_all would materialize the full export.
    with session_scope() as session:
        result = session.execute(text(query), params).mappings()
        while True:
            rows = result.fetchmany(chunk_size)
            if not rows:
                break
            file_path = out_dir / f"part-{len(files):05d}.parquet"
            _write_parquet(file_path, [dict(row) for row in rows])
            row_count = len(rows)
            total_rows += row_count
            files.append(
                {
                    "path": project_relative_path(file_path),
                    "rows": row_count,
                    "bytes": file_path.stat().st_size,
                }
            )

    manifest = {
        "table": table,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "filters": {
            "start": start.isoformat() if start else None,
            "end": end.isoformat() if end else None,
            "ts_codes": [str(code).upper() for code in ts_codes or []],
            "limit": limit_value,
        },
        "rows": total_rows,
        "files": files,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {
        "output_dir": project_relative_path(out_dir),
        "manifest_path": project_relative_path(manifest_path),
        **manifest,
    }


def _selected_replay_tables(tables: list[str] | None) -> list[str]:
    if tables:
        unknown = sorted(set(tables) - set(HISTORY_TABLES))
        if unknown:
            raise ValueError(f"unknown DB-002G replay table(s): {', '.join(unknown)}")
        return tables
    plan = build_timescale_replay_plan()
    selected = [str(action["table_key"]) for action in plan["actions"] if action.get("table_key")]
    return selected or list(HISTORY_TABLES)


def _fact_replay_reason(check: dict[str, Any]) -> str:
    if check.get("status") == "empty_target":
        return "table has no rows; refill through its owning sync/backfill task"
    if check.get("status") == "ok":
        return "table is healthy; no replay needed"
    return f"manual review required for status={check.get('status')}"


def _target_table_diff(check: dict[str, Any], *, sample_rows: list[dict[str, Any]]) -> dict[str, Any]:
    target = str(check["target_table"])
    return {
        "source_table": None,
        "target_table": target,
        "status": str(check.get("status") or "unknown"),
        "target_count": check.get("target_count"),
        "sampled_target_rows": len(sample_rows),
        "target_sample": sample_rows,
        "recommendation": _diff_recommendation(status=str(check.get("status") or "unknown"), table_key=HISTORY_BY_TARGET.get(target, "-")),
    }


def _postgres_sample_rows_batch(
    checks: list[dict[str, Any]],
    *,
    limit: int,
) -> dict[str, list[dict[str, Any]]]:
    """Fetch all bounded per-table samples in one round trip.

    Unavailable/missing facts do not trigger a source-table probe.  Each live arm retains
    its own literal latest-month bounds and index-friendly ORDER/LIMIT before the UNION,
    allowing Timescale to exclude older chunks during planning.  A missing/untrusted
    materialized latest date skips that arm rather than falling back to an unbounded read.
    """

    segments: list[str] = []
    for check in checks:
        if str(check.get("status")) != "ok":
            continue
        table_name = str(check.get("target_table") or "")
        fact = EXPORTABLE_FACTS.get(table_name)
        if not fact:
            continue
        bounds = _materialized_sample_month_bounds(check)
        if bounds is None:
            continue
        month_start, next_month = bounds
        table = require_table(table_name, allowed=EXPORTABLE_FACTS)
        time_column = require_column(table, str(fact["time_column"]))
        entity_column = require_column(table, str(fact["entity_column"]))
        segments.append(
            f"SELECT '{table}'::text AS target_table, to_jsonb(sample_row) AS sample_row "
            f"FROM (SELECT * FROM {table} "
            f"WHERE {time_column} >= DATE '{month_start.isoformat()}' "
            f"AND {time_column} < DATE '{next_month.isoformat()}' "
            f"ORDER BY {time_column} DESC, {entity_column} LIMIT :limit) sample_row"
        )
    if not segments:
        return {}
    rows = fetch_all(" UNION ALL ".join(segments), {"limit": limit})
    result: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        sample = row.get("sample_row")
        if isinstance(sample, dict):
            result.setdefault(str(row["target_table"]), []).append(sample)
    return result


def _materialized_sample_month_bounds(check: dict[str, Any]) -> tuple[date, date] | None:
    """Return a trusted natural-month bound derived without touching a fact table."""

    details = check.get("details")
    target = details.get("target") if isinstance(details, dict) else None
    if not isinstance(target, dict):
        return None
    count_mode = str(target.get("count_mode") or "")
    if count_mode == "coverage_summary_ready":
        trusted = True
    elif count_mode == "coverage_snapshot":
        trusted = str(target.get("snapshot_status") or "").lower() == "ready"
    else:
        trusted = False
    if not trusted:
        return None
    raw_latest = target.get("latest")
    try:
        latest = raw_latest.date() if isinstance(raw_latest, datetime) else date.fromisoformat(str(raw_latest)[:10])
    except (TypeError, ValueError):
        return None
    month_start = latest.replace(day=1)
    next_month = (
        date(month_start.year + 1, 1, 1)
        if month_start.month == 12
        else date(month_start.year, month_start.month + 1, 1)
    )
    return month_start, next_month


def _diff_recommendation(*, status: str, table_key: str) -> str:
    if status == "ok":
        return "no action required"
    if status in {"count_mismatch", "sampled_missing_target", "sampled_value_mismatch"}:
        return f"run dry-run first, then replay with table {table_key} if the sample confirms the gap"
    if status == "sampled_extra_target":
        return "review target-only sample before pruning; replay will not delete target rows"
    return "manual review required"


def _export_query(
    *,
    table: str,
    time_column: str,
    entity_column: str,
    start: date | None,
    end: date | None,
    ts_codes: list[str] | None,
    limit: int | None,
) -> tuple[str, dict[str, Any]]:
    table = require_table(table, allowed=EXPORTABLE_FACTS)
    time_column = require_column(table, time_column)
    entity_column = require_column(table, entity_column)
    where = []
    params: dict[str, Any] = {}
    if start:
        where.append(f"{time_column} >= :start")
        params["start"] = start
    if end:
        where.append(f"{time_column} <= :end")
        params["end"] = end
    if ts_codes:
        where.append(f"{entity_column} = ANY(:ts_codes)")
        params["ts_codes"] = [str(code).upper() for code in ts_codes if code]
    sql = f"SELECT * FROM {table}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += f" ORDER BY {time_column} DESC, {entity_column}"
    if limit is not None:
        sql += " LIMIT :limit"
        params["limit"] = limit
    return sql, params


def _export_directory(*, table: str, output_root: str | Path | None) -> Path:
    root = resolve_project_path(output_root) if output_root else resolve_project_path("data/exports/timescale")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_dir = root / table / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def _write_parquet(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    try:
        import pandas as pd
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Timescale export requires pandas") from exc
    dataframe = pd.DataFrame(rows)
    try:
        dataframe.to_parquet(path, index=False)
    except Exception:
        path.write_text(dataframe.to_json(orient="records", force_ascii=False, lines=True), encoding="utf-8")
