from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from datetime import date, datetime, timedelta
import re
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, fetch_one, fetch_val, session_scope
from src.services.ops import config_service
from src.services.market.dragon_tiger_market_service import fetch_dragon_tiger
from src.services.market.fund_flow_unified_service import fetch_historical_daily_fund_flow
from src.services.providers.ths_hot_service import fetch_hot_stocks
from src.services.data_sync.coverage_read_service import (
    dataset_items_by_table,
    read_materialized_coverage_facts,
    ready_summary,
)


SIGNAL_TABLES = {
    "stock_fund_flow_daily": {
        "table": "ts_stock_fund_flows",
        "time_column": "trade_date",
        "entity_column": "ts_code",
        "kind": "per_symbol_daily",
    },
    "stock_fund_flow_minutes": {
        "table": "ts_stock_fund_flow_minutes",
        "time_column": "trade_time",
        "entity_column": "ts_code",
        "kind": "per_symbol_minute",
    },
    "ths_hot_stocks": {
        "table": "ts_ths_hot_stocks",
        "time_column": "snapshot_time",
        "entity_column": "ts_code",
        "kind": "snapshot",
    },
    "dragon_tiger_details": {
        "table": "ts_dragon_tiger_details",
        "time_column": "trade_date",
        "entity_column": "ts_code",
        "kind": "event_daily",
    },
}
SUPPORTED_SIGNAL_CODE_RE = re.compile(r"^\d{6}\.(SH|SZ)$")


def build_market_signal_coverage_report(
    *,
    days: int = 365,
    max_symbols: int = 80,
    ts_codes: list[str] | None = None,
    align_to_quote_history_start: bool = False,
) -> dict[str, Any]:
    end = date.today()
    universe = _priority_universe(max_symbols=max_symbols, ts_codes=ts_codes)
    start = _coverage_start(end=end, days=days, universe=universe, align_to_quote_history_start=align_to_quote_history_start)
    trade_dates = _trade_dates(start, end)
    checks = {
        "stock_fund_flow_daily": _daily_fund_flow_check(start=start, end=end, trade_dates=trade_dates, universe=universe),
        "stock_fund_flow_minutes": _generic_fact_check("stock_fund_flow_minutes", start=start, end=end),
        "ths_hot_stocks": _ths_hot_check(start=start, end=end, trade_dates=trade_dates),
        "dragon_tiger_details": _dragon_tiger_check(start=start, end=end, trade_dates=trade_dates),
    }
    gaps = [gap for check in checks.values() for gap in check.get("gaps", [])]
    return {
        "status": _overall_status(checks),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "days": max(1, int(days)),
        "align_to_quote_history_start": bool(align_to_quote_history_start),
        "trade_days": len(trade_dates),
        "priority_universe": universe,
        "checks": checks,
        "gaps": gaps[:200],
        "gap_count": len(gaps),
        "backfill_plan": build_market_signal_backfill_plan(
            days=days,
            max_symbols=max_symbols,
            ts_codes=ts_codes,
            align_to_quote_history_start=align_to_quote_history_start,
        ),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def build_market_signal_quality_report(
    *,
    start: date | None = None,
    end: date | None = None,
    ts_codes: list[str] | None = None,
    max_missing: int = 50,
    active_lag_days: int = 10,
) -> dict[str, Any]:
    """Post-backfill quality audit for market signal facts.

    Daily fund flow is checked against `ts_daily_quotes` because it is expected to be
    backfillable by symbol/date. Snapshot/event/realtime signal tables are summarized
    with explicit limitations so they are not misread as daily historical gaps.
    """
    facts = read_materialized_coverage_facts()
    if not facts.get("available"):
        return {
            "status": "degraded",
            "reason": facts.get("reason") or "materialized coverage unavailable",
            "datasets": {},
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
    quote_summary = ready_summary(facts, "ts_daily_quotes")
    if quote_summary is None:
        return {
            "status": "degraded",
            "reason": "ts_daily_quotes coverage summary is not READY",
            "datasets": {},
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
    span = {
        "count": quote_summary.get("count"),
        "symbols": quote_summary.get("distinct_entities"),
        "earliest": _date_value(quote_summary.get("earliest")),
        "latest": _date_value(quote_summary.get("latest")),
        "summary_refreshed_at": quote_summary.get("updated_at"),
    }
    if not span.get("latest"):
        return {
            "status": "blocked",
            "reason": "ts_daily_quotes is empty for selected universe",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
    start_date = start or span["earliest"]
    end_date = end or span["latest"]
    signal_end_date = max(end_date, date.today())
    active_cutoff = end_date - timedelta(days=max(0, int(active_lag_days)))
    codes = _normalize_codes(ts_codes or []) or None
    by_table = dataset_items_by_table(facts)
    daily = _materialized_signal_quality(by_table.get("ts_stock_fund_flows"), table="ts_stock_fund_flows")
    datasets = {
        "stock_fund_flow_daily": daily,
        "stock_fund_flow_minutes": {
            **_materialized_signal_quality(by_table.get("ts_stock_fund_flow_minutes"), table="ts_stock_fund_flow_minutes"),
            "quality_note": "realtime/minute cache; not expected to match every historical quote day",
        },
        "ths_hot_stocks": {
            **_materialized_signal_quality(by_table.get("ts_ths_hot_stocks"), table="ts_ths_hot_stocks"),
            "quality_note": "snapshot-only source; old snapshots cannot be reconstructed after the fact",
        },
        "dragon_tiger_details": {
            **_materialized_signal_quality(by_table.get("ts_dragon_tiger_details"), table="ts_dragon_tiger_details"),
            "quality_note": "event-driven dataset; zero rows on a trade date may be normal when no billboard event occurred",
        },
    }
    blockers: list[str] = []
    warnings: list[str] = [
        "quality report uses the latest materialized coverage snapshot; per-symbol gap detail is unavailable on the GET path"
    ]
    if codes or start is not None or end is not None:
        warnings.append("requested filters are not represented by the global snapshot; values are degraded rather than recomputed")
    if daily.get("fund_latest") and daily.get("quote_latest") and str(daily["fund_latest"]) > str(daily["quote_latest"]):
        warnings.append("daily fund flow is newer than local quotes; run market incremental quote sync when needed")
    if daily.get("historical_only_missing_symbols"):
        warnings.append("remaining daily fund-flow gaps are historical-only, stale/delisted, or upstream-start-date limits")
    if datasets["ths_hot_stocks"].get("status") in {"empty", "gap", "stale"}:
        warnings.append("THS hot list has snapshot gaps; increase future schedule frequency instead of backfilling old snapshots")
    if datasets["stock_fund_flow_minutes"].get("summary", {}).get("count") == 0:
        warnings.append("minute fund-flow cache is empty for this window; this is only needed for intraday views")

    status = "degraded" if codes or start is not None or end is not None else "ready_with_known_limits"
    return {
        "status": status,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "signal_end_date": signal_end_date.isoformat(),
        "active_cutoff": active_cutoff.isoformat(),
        "selected_ts_codes": codes,
        "quote_span": {k: _iso(v) if k in {"earliest", "latest"} else v for k, v in span.items()},
        "datasets": datasets,
        "blockers": blockers,
        "warnings": warnings,
        "next_actions": _quality_next_actions(blockers=blockers, warnings=warnings, daily=daily),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def _materialized_signal_quality(item: dict[str, Any] | None, *, table: str) -> dict[str, Any]:
    if not isinstance(item, dict) or not isinstance(item.get("coverage"), dict):
        return {
            "status": "unavailable",
            "table": table,
            "summary": {"count": None, "distinct_entities": None, "earliest": None, "latest": None},
            "reason": "materialized dataset coverage unavailable",
        }
    coverage = item["coverage"]
    return {
        "status": str(item.get("status") or "unavailable"),
        "table": table,
        "summary": {
            "count": coverage.get("rows"),
            "distinct_entities": coverage.get("entities"),
            "earliest": coverage.get("earliest"),
            "latest": coverage.get("latest"),
            "ingest_batches": None,
        },
        "eligible_quote_symbols": None,
        "symbols_with_fund_flow": None,
        "full_coverage_symbols": None,
        "partial_symbols": None,
        "no_fund_symbols": None,
        "active_missing_symbols": None,
        "historical_only_missing_symbols": None,
        "quote_points": None,
        "fund_points": None,
        "missing_points": None,
        "point_coverage_ratio": None,
        "symbol_coverage_ratio": None,
        "quote_earliest": None,
        "quote_latest": None,
        "fund_earliest": coverage.get("earliest"),
        "fund_latest": coverage.get("latest"),
        "top_missing_symbols": [],
        "gaps": [],
        "snapshot_generated_at": item.get("generated_at"),
    }


def render_market_signal_quality_markdown(report: dict[str, Any]) -> str:
    daily = report.get("datasets", {}).get("stock_fund_flow_daily", {})
    lines = [
        "# DB-002F Market Signal Quality Audit",
        "",
        f"- generated_at: {report.get('generated_at')}",
        f"- status: {report.get('status')}",
        f"- window: {report.get('start_date')} -> {report.get('end_date')}",
        f"- signal_window_end: {report.get('signal_end_date')}",
        f"- active_cutoff: {report.get('active_cutoff')}",
        "",
        "## Daily Fund Flow",
        "",
        f"- eligible_quote_symbols: {daily.get('eligible_quote_symbols')}",
        f"- symbols_with_fund_flow: {daily.get('symbols_with_fund_flow')}",
        f"- full_coverage_symbols: {daily.get('full_coverage_symbols')}",
        f"- partial_symbols: {daily.get('partial_symbols')}",
        f"- no_fund_symbols: {daily.get('no_fund_symbols')}",
        f"- quote_points: {daily.get('quote_points')}",
        f"- fund_points: {daily.get('fund_points')}",
        f"- missing_points: {daily.get('missing_points')}",
        f"- point_coverage_ratio: {daily.get('point_coverage_ratio')}",
        f"- active_missing_symbols: {daily.get('active_missing_symbols')}",
        f"- historical_only_missing_symbols: {daily.get('historical_only_missing_symbols')}",
        f"- quote_latest: {daily.get('quote_latest')}",
        f"- fund_latest: {daily.get('fund_latest')}",
        "",
        "## Other Signal Tables",
        "",
    ]
    for key in ("stock_fund_flow_minutes", "ths_hot_stocks", "dragon_tiger_details"):
        item = report.get("datasets", {}).get(key, {})
        summary = item.get("summary") or {}
        lines.extend(
            [
                f"### {key}",
                "",
                f"- status: {item.get('status')}",
                f"- rows: {summary.get('count')}",
                f"- distinct_entities: {summary.get('distinct_entities')}",
                f"- earliest: {summary.get('earliest')}",
                f"- latest: {summary.get('latest')}",
                f"- note: {item.get('quality_note') or item.get('note')}",
                "",
            ]
        )
    lines.extend(["## Warnings", ""])
    warnings = report.get("warnings") or []
    lines.extend([f"- {item}" for item in warnings] or ["- none"])
    lines.extend(["", "## Blockers", ""])
    blockers = report.get("blockers") or []
    lines.extend([f"- {item}" for item in blockers] or ["- none"])
    lines.extend(["", "## Next Actions", ""])
    lines.extend([f"- {item}" for item in report.get("next_actions") or []] or ["- none"])
    missing = daily.get("top_missing_symbols") or []
    if missing:
        lines.extend(["", "## Top Missing Symbols", ""])
        lines.append("| ts_code | name | status | quote_days | fund_days | missing | quote_latest | active_recent |")
        lines.append("| --- | --- | --- | ---: | ---: | ---: | --- | --- |")
        for row in missing[:30]:
            lines.append(
                "| {ts_code} | {name} | {status} | {quote_days} | {fund_days} | {missing_points} | {quote_latest} | {active_recent} |".format(
                    ts_code=row.get("ts_code"),
                    name=row.get("name") or "",
                    status=row.get("stock_status") or "",
                    quote_days=row.get("quote_days"),
                    fund_days=row.get("fund_days"),
                    missing_points=row.get("missing_points"),
                    quote_latest=row.get("quote_latest"),
                    active_recent=row.get("active_recent"),
                )
            )
    lines.append("")
    return "\n".join(lines)


def build_market_signal_backfill_plan(
    *,
    days: int = 365,
    max_symbols: int = 80,
    ts_codes: list[str] | None = None,
    align_to_quote_history_start: bool = False,
) -> dict[str, Any]:
    end = date.today()
    universe = _priority_universe(max_symbols=max_symbols, ts_codes=ts_codes)
    start = _coverage_start(end=end, days=days, universe=universe, align_to_quote_history_start=align_to_quote_history_start)
    trade_dates = _trade_dates(start, end)
    missing_symbols = _fund_flow_missing_symbols(start=start, end=end, trade_dates=trade_dates, universe=universe)
    actions: list[dict[str, Any]] = []
    for item in missing_symbols[:max_symbols]:
        action_start = item.get("quote_earliest") if align_to_quote_history_start else None
        actions.append(
            {
                "action": "fetch_historical_daily_fund_flow",
                "dataset": "stock_fund_flow_daily",
                "ts_code": item["ts_code"],
                "start_date": str(action_start or start.isoformat()),
                "end_date": end.isoformat(),
                "missing_trade_days": item["missing_trade_days"],
                "expected_points": item["expected_points"],
                "actual_points": item["actual_points"],
                "reason": "priority symbol daily fund-flow coverage gap",
            }
        )
    dragon_rows = _rows_by_trade_date("ts_dragon_tiger_details", "trade_date", start, end)
    if sum(dragon_rows.values()) == 0:
        actions.append(
            {
                "action": "fetch_dragon_tiger",
                "dataset": "dragon_tiger_details",
                "days_back": max(1, int(days)),
                "page_size": 500,
                "reason": "no dragon-tiger rows in selected window",
            }
        )
    hot_rows = _rows_by_trade_date("ts_ths_hot_stocks", "trade_date", start, end)
    recent_trade_dates = trade_dates[-20:]
    hot_recent_missing = [d for d in recent_trade_dates if hot_rows.get(d, 0) == 0]
    if hot_recent_missing:
        actions.append(
            {
                "action": "capture_ths_hot_snapshot",
                "dataset": "ths_hot_stocks",
                "hot_type": "day",
                "list_type": "normal",
                "limit": 100,
                "reason": "ths hot is snapshot-only; cannot reconstruct old snapshots, capture current snapshot and increase schedule frequency",
                "missing_recent_trade_dates": [d.isoformat() for d in hot_recent_missing[:20]],
            }
        )
    return {
        "status": "ready" if actions else "no_action_needed",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "align_to_quote_history_start": bool(align_to_quote_history_start),
        "actions": actions,
        "action_count": len(actions),
        "notes": [
            "ths_hot_stocks is snapshot data; historical gaps before capture time cannot be fully reconstructed from the current API.",
            "stock_fund_flow_daily can be backfilled per priority symbol through Tushare moneyflow with Eastmoney daily fallback.",
            "dragon_tiger_details can be refreshed by a wider Eastmoney datacenter window, but zero rows may also mean no eligible billboard events.",
        ],
    }


def run_market_signal_backfill(
    *,
    days: int = 365,
    max_symbols: int = 20,
    ts_codes: list[str] | None = None,
    include_fund_flow: bool = True,
    include_dragon_tiger: bool = True,
    include_hot_snapshot: bool = True,
    align_to_quote_history_start: bool = False,
    fund_flow_workers: int | None = None,
    dry_run: bool = True,
    progress_callback: Any | None = None,
    cancel_check: Any | None = None,
) -> dict[str, Any]:
    plan = build_market_signal_backfill_plan(
        days=days,
        max_symbols=max_symbols,
        ts_codes=ts_codes,
        align_to_quote_history_start=align_to_quote_history_start,
    )
    if dry_run:
        return {"dry_run": True, "plan": plan, "results": []}
    results: list[dict[str, Any]] = []
    executable_actions = [
        action for action in plan["actions"]
        if (
            (action["dataset"] == "stock_fund_flow_daily" and include_fund_flow)
            or (action["dataset"] == "dragon_tiger_details" and include_dragon_tiger)
            or (action["dataset"] == "ths_hot_stocks" and include_hot_snapshot)
        )
    ]
    total = len(executable_actions)
    if progress_callback:
        progress_callback(0, total, "market signal backfill planned")
    completed = 0
    fund_actions = [action for action in executable_actions if action["dataset"] == "stock_fund_flow_daily"]
    other_actions = [action for action in executable_actions if action["dataset"] != "stock_fund_flow_daily"]
    workers = config_service.get_system_tushare_parallel_workers(fund_flow_workers)
    if fund_actions and include_fund_flow and workers > 1:
        fund_result = _run_fund_flow_actions_concurrently(
            fund_actions,
            workers=workers,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            completed_offset=completed,
            total=total,
        )
        results.extend(fund_result["results"])
        completed += int(fund_result["completed"])
        if fund_result.get("cancelled"):
            return {"cancelled": True, "dry_run": False, "plan": plan, "results": results}
    else:
        for action in fund_actions:
            if cancel_check and cancel_check():
                return {"cancelled": True, "dry_run": False, "plan": plan, "results": results}
            if progress_callback:
                progress_callback(completed, total, f"{action['dataset']} {action.get('ts_code') or action['action']}")
            results.append(_execute_fund_flow_action(action))
            completed += 1
            if progress_callback:
                progress_callback(completed, total, f"{action['dataset']} done")

    for action in other_actions:
        if cancel_check and cancel_check():
            return {"cancelled": True, "dry_run": False, "plan": plan, "results": results}
        if progress_callback:
            progress_callback(completed, total, f"{action['dataset']} {action.get('ts_code') or action['action']}")
        if action["dataset"] == "dragon_tiger_details" and include_dragon_tiger:
            try:
                result = fetch_dragon_tiger(days_back=int(action["days_back"]), page_size=int(action["page_size"]), prefer_cache=False)
                results.append(
                    {
                        "action": action["action"],
                        "dataset": action["dataset"],
                        "items": len(result.get("items") or []),
                        "timescale_synced": result.get("timescale_synced"),
                        "error": result.get("error"),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                results.append({"action": action["action"], "dataset": action["dataset"], "error": str(exc)[:300]})
        elif action["dataset"] == "ths_hot_stocks" and include_hot_snapshot:
            try:
                items = fetch_hot_stocks(
                    hot_type=str(action.get("hot_type") or "day"),
                    list_type=str(action.get("list_type") or "normal"),
                    limit=int(action.get("limit") or 100),
                    prefer_cache=False,
                )
                results.append({"action": action["action"], "dataset": action["dataset"], "items": len(items)})
            except Exception as exc:  # noqa: BLE001
                results.append({"action": action["action"], "dataset": action["dataset"], "error": str(exc)[:300]})
        if progress_callback:
            completed += 1
            progress_callback(completed, total, f"{action['dataset']} done")
    return {
        "dry_run": False,
        "plan": plan,
        "results": results,
        "report_after": build_market_signal_coverage_report(
            days=days,
            max_symbols=max_symbols,
            ts_codes=ts_codes,
            align_to_quote_history_start=align_to_quote_history_start,
        ),
    }


def _execute_fund_flow_action(action: dict[str, Any]) -> dict[str, Any]:
    try:
        result = fetch_historical_daily_fund_flow(
            action["ts_code"],
            start_date=date.fromisoformat(action["start_date"]),
            end_date=date.fromisoformat(action["end_date"]),
            limit=0,
            force_refresh=True,
        )
        return {
            "action": action["action"],
            "dataset": action["dataset"],
            "ts_code": action["ts_code"],
            "start_date": action["start_date"],
            "end_date": action["end_date"],
            "timescale_synced": result.get("timescale_synced"),
            "points": len(result.get("points") or []),
            "errors": result.get("errors") or [],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "action": action["action"],
            "dataset": action["dataset"],
            "ts_code": action["ts_code"],
            "start_date": action["start_date"],
            "end_date": action["end_date"],
            "error": str(exc)[:300],
        }


def _run_fund_flow_actions_concurrently(
    actions: list[dict[str, Any]],
    *,
    workers: int,
    progress_callback: Any | None,
    cancel_check: Any | None,
    completed_offset: int,
    total: int,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    completed = 0
    next_index = 0
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="fund-flow-backfill") as executor:
        futures: dict[Any, dict[str, Any]] = {}

        def submit_more() -> None:
            nonlocal next_index
            while next_index < len(actions) and len(futures) < workers:
                if cancel_check and cancel_check():
                    return
                action = actions[next_index]
                next_index += 1
                futures[executor.submit(_execute_fund_flow_action, action)] = action
                if progress_callback:
                    progress_callback(
                        completed_offset + completed,
                        total,
                        f"stock_fund_flow_daily queued {action['ts_code']}",
                    )

        submit_more()
        while futures:
            if cancel_check and cancel_check():
                executor.shutdown(wait=False, cancel_futures=True)
                return {"cancelled": True, "completed": completed, "results": results}
            try:
                done_iter = as_completed(list(futures), timeout=1.0)
                future = next(done_iter)
            except TimeoutError:
                continue
            action = futures.pop(future)
            try:
                results.append(future.result())
            except Exception as exc:  # noqa: BLE001
                results.append({"action": action.get("action"), "dataset": action.get("dataset"), "ts_code": action.get("ts_code"), "error": str(exc)[:300]})
            completed += 1
            if progress_callback:
                progress_callback(
                    completed_offset + completed,
                    total,
                    f"stock_fund_flow_daily done {action['ts_code']}",
                )
            submit_more()
    return {"cancelled": False, "completed": completed, "results": results}


def _overall_status(checks: dict[str, dict[str, Any]]) -> str:
    statuses = {check.get("status") for check in checks.values()}
    if "missing_table" in statuses:
        return "blocked"
    if statuses.intersection({"empty", "gap", "stale"}):
        return "ready_with_gaps"
    return "ready"


def _quote_span(*, ts_codes: list[str] | None = None) -> dict[str, Any]:
    # perf 修车 F11:span 改读 data_coverage_summary 物化(per-code row_count/earliest/latest·
    # off-peak 日刷)——原 ts_daily_quotes 无时间谓词全 chunk 聚合(时序库最贵扫描)退役。
    # 全史语义保留(summary 即全史 per-code 聚合·不加下界);count=SUM(row_count)/symbols=有行代码数/
    # earliest,latest=MIN/MAX 与原逐位同口径;代价=随刷新节奏滞后,附 summary_refreshed_at 留观测。
    code_filter = ""
    params: dict[str, Any] = {}
    codes = _normalize_codes(ts_codes or [])
    if codes:
        code_filter = "AND ts_code = ANY(:codes)"
        params["codes"] = codes
    row = fetch_one(
        f"""
        SELECT COALESCE(SUM(row_count), 0) AS count,
               COUNT(*) AS symbols,
               MIN(earliest) AS earliest,
               MAX(latest) AS latest,
               MAX(updated_at) AS summary_refreshed_at
        FROM data_coverage_summary
        WHERE table_name = 'ts_daily_quotes'
          AND ts_code ~ '^[0-9]{{6}}\\.(SH|SZ)$'
          {code_filter}
        """,
        params,
    )
    return {
        "count": int(row["count"] or 0),
        "symbols": int(row["symbols"] or 0),
        "earliest": row["earliest"],
        "latest": row["latest"],
        "summary_refreshed_at": row.get("summary_refreshed_at"),
    }


def _daily_fund_flow_quality(
    *,
    start: date,
    end: date,
    active_cutoff: date,
    ts_codes: list[str] | None,
    max_missing: int,
) -> dict[str, Any]:
    code_filter = ""
    params: dict[str, Any] = {"start": start, "end": end, "active_cutoff": active_cutoff, "limit": max(1, int(max_missing))}
    if ts_codes:
        code_filter = "AND ts_code = ANY(:codes)"
        params["codes"] = ts_codes
    aggregate_sql = f"""
        WITH q AS (
            SELECT ts_code, COUNT(*) AS quote_days,
                   COUNT(*) FILTER (WHERE trade_date >= :active_cutoff) AS recent_quote_days,
                   MIN(trade_date) AS quote_earliest, MAX(trade_date) AS quote_latest
            FROM ts_daily_quotes
            WHERE trade_date BETWEEN :start AND :end
              AND ts_code ~ '^[0-9]{{6}}\\.(SH|SZ)$'
              {code_filter}
            GROUP BY ts_code
        ),
        f AS (
            SELECT ts_code, COUNT(DISTINCT trade_date) AS fund_days,
                   COUNT(DISTINCT trade_date) FILTER (WHERE trade_date >= :active_cutoff) AS recent_fund_days,
                   MIN(trade_date) AS fund_earliest, MAX(trade_date) AS fund_latest
            FROM ts_stock_fund_flows
            WHERE frequency = 'daily'
              AND trade_date BETWEEN :start AND :end
              AND ts_code ~ '^[0-9]{{6}}\\.(SH|SZ)$'
              {code_filter}
            GROUP BY ts_code
        ),
        joined AS (
            SELECT q.*, COALESCE(f.fund_days, 0) AS fund_days,
                   COALESCE(f.recent_fund_days, 0) AS recent_fund_days,
                   f.fund_earliest, f.fund_latest,
                   GREATEST(q.quote_days - COALESCE(f.fund_days, 0), 0) AS missing_points
            FROM q LEFT JOIN f USING (ts_code)
        )
        SELECT COUNT(*) AS eligible_quote_symbols,
               COUNT(*) FILTER (WHERE fund_days > 0) AS symbols_with_fund_flow,
               COUNT(*) FILTER (WHERE missing_points = 0) AS full_coverage_symbols,
               COUNT(*) FILTER (WHERE fund_days > 0 AND missing_points > 0) AS partial_symbols,
               COUNT(*) FILTER (WHERE fund_days = 0) AS no_fund_symbols,
               COUNT(*) FILTER (WHERE GREATEST(recent_quote_days - recent_fund_days, 0) > 0) AS active_missing_symbols,
               COUNT(*) FILTER (WHERE missing_points > 0 AND GREATEST(recent_quote_days - recent_fund_days, 0) = 0) AS historical_only_missing_symbols,
               SUM(quote_days) AS quote_points,
               SUM(fund_days) AS fund_points,
               SUM(missing_points) AS missing_points,
               MIN(quote_earliest) AS quote_earliest,
               MAX(quote_latest) AS quote_latest,
               MIN(fund_earliest) AS fund_earliest,
               MAX(fund_latest) AS fund_latest
        FROM joined
    """
    missing_sql = f"""
        WITH q AS (
            SELECT ts_code, COUNT(*) AS quote_days,
                   COUNT(*) FILTER (WHERE trade_date >= :active_cutoff) AS recent_quote_days,
                   MIN(trade_date) AS quote_earliest, MAX(trade_date) AS quote_latest
            FROM ts_daily_quotes
            WHERE trade_date BETWEEN :start AND :end
              AND ts_code ~ '^[0-9]{{6}}\\.(SH|SZ)$'
              {code_filter}
            GROUP BY ts_code
        ),
        f AS (
            SELECT ts_code, COUNT(DISTINCT trade_date) AS fund_days,
                   COUNT(DISTINCT trade_date) FILTER (WHERE trade_date >= :active_cutoff) AS recent_fund_days,
                   MIN(trade_date) AS fund_earliest, MAX(trade_date) AS fund_latest
            FROM ts_stock_fund_flows
            WHERE frequency = 'daily'
              AND trade_date BETWEEN :start AND :end
              AND ts_code ~ '^[0-9]{{6}}\\.(SH|SZ)$'
              {code_filter}
            GROUP BY ts_code
        )
        SELECT q.ts_code, m.name, m.status AS stock_status,
               q.quote_days, COALESCE(f.fund_days, 0) AS fund_days,
               GREATEST(q.quote_days - COALESCE(f.fund_days, 0), 0) AS missing_points,
               GREATEST(q.recent_quote_days - COALESCE(f.recent_fund_days, 0), 0) AS recent_missing_points,
               q.quote_earliest, q.quote_latest, f.fund_earliest, f.fund_latest,
               (GREATEST(q.recent_quote_days - COALESCE(f.recent_fund_days, 0), 0) > 0) AS active_recent
        FROM q
        LEFT JOIN f USING (ts_code)
        LEFT JOIN stock_metadata m USING (ts_code)
        WHERE GREATEST(q.quote_days - COALESCE(f.fund_days, 0), 0) > 0
        ORDER BY active_recent DESC, recent_missing_points DESC, missing_points DESC, q.ts_code
        LIMIT :limit
    """
    with session_scope() as session:
        row = session.execute(text(aggregate_sql), params).mappings().one()
        missing_rows = session.execute(text(missing_sql), params).mappings().all()
    quote_points = int(row["quote_points"] or 0)
    fund_points = int(row["fund_points"] or 0)
    missing_points = int(row["missing_points"] or 0)
    return {
        "status": "ok" if missing_points == 0 else "gap",
        "table": "ts_stock_fund_flows",
        "eligible_quote_symbols": int(row["eligible_quote_symbols"] or 0),
        "symbols_with_fund_flow": int(row["symbols_with_fund_flow"] or 0),
        "full_coverage_symbols": int(row["full_coverage_symbols"] or 0),
        "partial_symbols": int(row["partial_symbols"] or 0),
        "no_fund_symbols": int(row["no_fund_symbols"] or 0),
        "active_missing_symbols": int(row["active_missing_symbols"] or 0),
        "historical_only_missing_symbols": int(row["historical_only_missing_symbols"] or 0),
        "quote_points": quote_points,
        "fund_points": fund_points,
        "missing_points": missing_points,
        "point_coverage_ratio": round(fund_points / quote_points, 6) if quote_points else None,
        "symbol_coverage_ratio": round(int(row["symbols_with_fund_flow"] or 0) / int(row["eligible_quote_symbols"] or 1), 6),
        "quote_earliest": _iso(row["quote_earliest"]),
        "quote_latest": _iso(row["quote_latest"]),
        "fund_earliest": _iso(row["fund_earliest"]),
        "fund_latest": _iso(row["fund_latest"]),
        "top_missing_symbols": [_quality_missing_row(item) for item in missing_rows],
    }


def _quality_missing_row(row: Any) -> dict[str, Any]:
    return {
        "ts_code": row.get("ts_code"),
        "name": row.get("name"),
        "stock_status": row.get("stock_status"),
        "quote_days": int(row.get("quote_days") or 0),
        "fund_days": int(row.get("fund_days") or 0),
        "missing_points": int(row.get("missing_points") or 0),
        "recent_missing_points": int(row.get("recent_missing_points") or 0),
        "quote_earliest": _iso(row.get("quote_earliest")),
        "quote_latest": _iso(row.get("quote_latest")),
        "fund_earliest": _iso(row.get("fund_earliest")),
        "fund_latest": _iso(row.get("fund_latest")),
        "active_recent": bool(row.get("active_recent")),
    }


def _quality_next_actions(*, blockers: list[str], warnings: list[str], daily: dict[str, Any]) -> list[str]:
    actions: list[str] = []
    if daily.get("active_missing_symbols"):
        actions.append("Run a targeted fund-flow backfill for active_missing_symbols before closing DB-002F.")
    if daily.get("fund_latest") and daily.get("quote_latest") and str(daily["fund_latest"]) > str(daily["quote_latest"]):
        actions.append("Run market incremental quote/basic sync so quote history catches up with fund-flow dates.")
    if daily.get("historical_only_missing_symbols"):
        actions.append("Classify historical-only missing symbols as known upstream/start-date limits instead of retrying full backfill.")
    actions.append("Keep THS hot snapshots on scheduled capture; do not treat old snapshot gaps as backfillable history.")
    actions.append("Keep dragon-tiger refresh as event-window sync; zero rows on quiet trade dates can be normal.")
    return actions


def _table_exists(table: str) -> bool:
    return bool(fetch_val("SELECT to_regclass(:table)", {"table": f"public.{table}"}))


def _coverage_start(*, end: date, days: int, universe: list[dict[str, Any]], align_to_quote_history_start: bool) -> date:
    fallback = end - timedelta(days=max(1, int(days)))
    if not align_to_quote_history_start or not universe or not _table_exists("ts_daily_quotes"):
        return fallback
    codes = [row["ts_code"] for row in universe]
    earliest = fetch_val(
        """
        SELECT MIN(trade_date)
        FROM ts_daily_quotes
        WHERE ts_code = ANY(:codes)
        """,
        {"codes": codes},
    )
    return earliest if isinstance(earliest, date) else fallback


def _priority_universe(*, max_symbols: int, ts_codes: list[str] | None) -> list[dict[str, Any]]:
    if ts_codes:
        return [{"ts_code": code.upper(), "source": "request"} for code in _normalize_codes(ts_codes)[:max_symbols]]
    rows = fetch_all(
        # tenant-ok: system coverage universe only aggregates DISTINCT ts_code/source, no user rows returned.
        """
        WITH candidates AS (
            SELECT DISTINCT ts_code, 'position' AS source, 1 AS weight
            FROM account_positions
            WHERE status = 'ACTIVE' AND ts_code IS NOT NULL
            UNION ALL
            SELECT DISTINCT ts_code, 'watchlist' AS source, 2 AS weight
            FROM watchlist
            WHERE status = 'ACTIVE' AND ts_code IS NOT NULL
            UNION ALL
            SELECT DISTINCT ts_code, 'recent_event' AS source, 3 AS weight
            FROM event_stock_impacts
            WHERE ts_code IS NOT NULL
            UNION ALL
            SELECT ts_code, 'stock_metadata' AS source, 4 AS weight
            FROM stock_metadata
            WHERE status IS DISTINCT FROM 'DELISTED' AND ts_code IS NOT NULL
        ),
        ranked AS (
            SELECT ts_code, MIN(weight) AS weight, MIN(source) AS source
            FROM candidates
            GROUP BY ts_code
        )
        SELECT ts_code, source
        FROM ranked
        ORDER BY weight, ts_code
        LIMIT :limit
        """,
        {"limit": max(1, int(max_symbols)) * 5},
    )
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        if not SUPPORTED_SIGNAL_CODE_RE.match(code) or code in seen:
            continue
        out.append({"ts_code": code, "source": row.get("source")})
        seen.add(code)
        if len(out) >= max_symbols:
            break
    return out


def _normalize_codes(values: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        code = str(value or "").strip().upper()
        if code and SUPPORTED_SIGNAL_CODE_RE.match(code) and code not in seen:
            out.append(code)
            seen.add(code)
    return out


def _trade_dates(start: date, end: date) -> list[date]:
    if not _table_exists("ts_daily_quotes"):
        return []
    rows = fetch_all(
        """
        SELECT DISTINCT trade_date
        FROM ts_daily_quotes
        WHERE trade_date BETWEEN :start AND :end
        ORDER BY trade_date
        """,
        {"start": start, "end": end},
    )
    return [row["trade_date"] for row in rows if isinstance(row.get("trade_date"), date)]


def _daily_fund_flow_check(*, start: date, end: date, trade_dates: list[date], universe: list[dict[str, Any]]) -> dict[str, Any]:
    if not _table_exists("ts_stock_fund_flows"):
        return {"status": "missing_table", "table": "ts_stock_fund_flows", "gaps": []}
    missing = _fund_flow_missing_symbols(start=start, end=end, trade_dates=trade_dates, universe=universe)
    summary = _table_summary("ts_stock_fund_flows", "trade_date", "ts_code", start, end)
    gap_rows = [
        {
            "dataset": "stock_fund_flow_daily",
            "kind": "symbol_gap",
            **item,
        }
        for item in missing[:100]
    ]
    status = "empty" if int(summary.get("count") or 0) == 0 else "gap" if missing else "ok"
    return {
        "status": status,
        "table": "ts_stock_fund_flows",
        "summary": summary,
        "expected_priority_points": len(trade_dates) * len(universe),
        "missing_symbol_count": len(missing),
        "missing_symbols": missing[:50],
        "gaps": gap_rows,
    }


def _fund_flow_missing_symbols(*, start: date, end: date, trade_dates: list[date], universe: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not universe or not trade_dates or not _table_exists("ts_stock_fund_flows"):
        return []
    codes = [row["ts_code"] for row in universe]
    with session_scope() as session:
        expected_rows = session.execute(
            text(
                """
                SELECT ts_code, COUNT(DISTINCT trade_date) AS expected_points,
                       MIN(trade_date) AS quote_earliest,
                       MAX(trade_date) AS quote_latest
                FROM ts_daily_quotes
                WHERE trade_date BETWEEN :start AND :end
                  AND ts_code = ANY(:codes)
                GROUP BY ts_code
                """
            ),
            {"start": start, "end": end, "codes": codes},
        ).mappings().all()
        rows = session.execute(
            text(
                """
                SELECT ts_code, COUNT(DISTINCT trade_date) AS actual_points,
                       MIN(trade_date) AS earliest, MAX(trade_date) AS latest
                FROM ts_stock_fund_flows
                WHERE frequency = 'daily'
                  AND trade_date BETWEEN :start AND :end
                  AND ts_code = ANY(:codes)
                GROUP BY ts_code
                """
            ),
            {"start": start, "end": end, "codes": codes},
        ).mappings().all()
    actuals = {row["ts_code"]: row for row in rows}
    expected_by_code = {row["ts_code"]: row for row in expected_rows}
    out: list[dict[str, Any]] = []
    for item in universe:
        code = item["ts_code"]
        expected_row = expected_by_code.get(code)
        expected = int(expected_row.get("expected_points") or 0) if expected_row else 0
        if expected == 0:
            continue
        row = actuals.get(code)
        actual = int(row.get("actual_points") or 0) if row else 0
        missing = max(0, expected - actual)
        if missing:
            out.append(
                {
                    "ts_code": code,
                    "source": item.get("source"),
                    "expected_points": expected,
                    "actual_points": actual,
                    "missing_trade_days": missing,
                    "coverage_ratio": round(actual / expected, 4) if expected else None,
                    "earliest": _iso(row.get("earliest")) if row else None,
                    "latest": _iso(row.get("latest")) if row else None,
                    "quote_earliest": _iso(expected_row.get("quote_earliest")) if expected_row else None,
                    "quote_latest": _iso(expected_row.get("quote_latest")) if expected_row else None,
                }
            )
    out.sort(key=lambda row: (int(row["missing_trade_days"]), row["ts_code"]), reverse=True)
    return out


def _generic_fact_check(name: str, *, start: date, end: date) -> dict[str, Any]:
    spec = SIGNAL_TABLES[name]
    table = spec["table"]
    if not _table_exists(table):
        return {"status": "missing_table", "table": table, "gaps": []}
    summary = _table_summary(table, spec["time_column"], spec["entity_column"], start, end)
    status = "empty" if int(summary.get("count") or 0) == 0 else "ok"
    return {"status": status, "table": table, "summary": summary, "gaps": []}


def _ths_hot_check(*, start: date, end: date, trade_dates: list[date]) -> dict[str, Any]:
    table = "ts_ths_hot_stocks"
    if not _table_exists(table):
        return {"status": "missing_table", "table": table, "gaps": []}
    summary = _table_summary(table, "snapshot_time", "ts_code", start, end)
    rows_by_day = _rows_by_trade_date(table, "trade_date", start, end)
    recent = trade_dates[-20:]
    missing_recent = [d for d in recent if rows_by_day.get(d, 0) == 0]
    gaps = [
        {"dataset": "ths_hot_stocks", "kind": "snapshot_missing", "trade_date": d.isoformat()}
        for d in missing_recent
    ]
    if int(summary.get("count") or 0) == 0:
        status = "empty"
    elif missing_recent:
        status = "gap"
    else:
        status = "ok"
    return {
        "status": status,
        "table": table,
        "summary": summary,
        "snapshot_days": sum(1 for d in trade_dates if rows_by_day.get(d, 0) > 0),
        "recent_missing_trade_dates": [d.isoformat() for d in missing_recent],
        "gaps": gaps,
        "note": "snapshot-only source; old gaps cannot be reconstructed unless snapshots were captured at that time",
    }


def _dragon_tiger_check(*, start: date, end: date, trade_dates: list[date]) -> dict[str, Any]:
    table = "ts_dragon_tiger_details"
    if not _table_exists(table):
        return {"status": "missing_table", "table": table, "gaps": []}
    summary = _table_summary(table, "trade_date", "ts_code", start, end)
    rows_by_day = _rows_by_trade_date(table, "trade_date", start, end)
    recent = trade_dates[-20:]
    recent_rows = sum(rows_by_day.get(d, 0) for d in recent)
    gaps = []
    status = "ok"
    if int(summary.get("count") or 0) == 0:
        status = "empty"
        gaps.append({"dataset": "dragon_tiger_details", "kind": "window_empty", "start_date": start.isoformat(), "end_date": end.isoformat()})
    elif recent and recent_rows == 0:
        status = "stale"
        gaps.append({"dataset": "dragon_tiger_details", "kind": "recent_window_empty", "trade_days": len(recent)})
    return {
        "status": status,
        "table": table,
        "summary": summary,
        "recent_rows": recent_rows,
        "active_trade_days": sum(1 for d in trade_dates if rows_by_day.get(d, 0) > 0),
        "gaps": gaps,
    }


def _table_summary(table: str, time_column: str, entity_column: str, start: date, end: date) -> dict[str, Any]:
    end_next = end + timedelta(days=1)
    row = fetch_one(
        f"""
        SELECT COUNT(*) AS count,
               COUNT(DISTINCT {entity_column}) AS distinct_entities,
               MIN({time_column}) AS earliest,
               MAX({time_column}) AS latest,
               COUNT(DISTINCT ingest_batch_id) FILTER (WHERE ingest_batch_id IS NOT NULL) AS ingest_batches
        FROM {table}
        WHERE {time_column} >= :start AND {time_column} < :end_next
        """,
        {"start": start, "end_next": end_next},
    )
    return {
        "count": int(row["count"] or 0),
        "distinct_entities": int(row["distinct_entities"] or 0),
        "earliest": _iso(row["earliest"]),
        "latest": _iso(row["latest"]),
        "ingest_batches": int(row["ingest_batches"] or 0),
    }


def _rows_by_trade_date(table: str, date_column: str, start: date, end: date) -> dict[date, int]:
    if not _table_exists(table):
        return {}
    cagg_rows = _rows_by_trade_date_cagg(table, date_column, start, end)
    if cagg_rows:
        return cagg_rows
    rows = fetch_all(
        f"""
        SELECT {date_column}::date AS trade_date, COUNT(*) AS rows
        FROM {table}
        WHERE {date_column} BETWEEN :start AND :end
        GROUP BY {date_column}::date
        """,
        {"start": start, "end": end},
    )
    return {row["trade_date"]: int(row["rows"] or 0) for row in rows if isinstance(row["trade_date"], date)}


def _rows_by_trade_date_cagg(table: str, date_column: str, start: date, end: date) -> dict[date, int]:
    if table != "ts_stock_fund_flow_minutes" or date_column != "trade_time":
        return {}
    if not _table_exists("ts_stock_fund_flow_minutes_daily_cagg"):
        return {}
    end_next = end + timedelta(days=1)
    rows = fetch_all(
        """
        SELECT bucket::date AS trade_date, rows
        FROM ts_stock_fund_flow_minutes_daily_cagg
        WHERE bucket >= :start AND bucket < :end_next
        """,
        {"start": start, "end_next": end_next},
    )
    return {row["trade_date"]: int(row["rows"] or 0) for row in rows if isinstance(row["trade_date"], date)}


def _iso(value: object) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()  # type: ignore[no-any-return]
    return str(value)


def _date_value(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            pass
    return None
