"""公告解析 / 入库服务。

按公告文本解析出结构化洞察（类型/风险/价值/指标/要点），落库 announcement_insights；
backfill / upgrade 走 sync-unit 重规划循环（P3f 折入 run_unit_replan_loop）。

CONSOLIDATE T2-SLIMMING GFS-R2：内部纯 helpers 拆到 `announcement_parser_parts/`（common
[imports+规则+tiny utils] / candidates[backfill 候选/单元规划] / insights[文本分析+价值评分]，
行为逐字等价、零逻辑改），经 `from ... import *` 在本模块再导出。公共 API（parse_and_store /
parse_announcement / list / ensure_report / backfill / upgrade）+ patch 耦合的 `_extract_pdf_body`
仍**定义在本模块**——`_extract_pdf_body` 调 `download_cninfo_pdf`（测试经
`announcement_parser_service.download_cninfo_pdf` monkeypatch），留主模块 → 走本模块 globals
查找，patch seam 不破。调用方/测试 import 零改。
"""
from __future__ import annotations

import math
import re
from decimal import Decimal
from typing import Any

from src.services.ops.announcement_parser_parts.common import *  # noqa: F401,F403
from src.services.ops.announcement_parser_parts.candidates import *  # noqa: F401,F403
from src.services.ops.announcement_parser_parts.insights import *  # noqa: F401,F403
from src.services.providers.pdf_processing_service import (
    PdfParserUnavailable,
    PdfProcessingError,
    invalidate_pdf_resource_cache,
    load_pdf_resource_singleflight,
    parse_pdf_isolated,
)


_PUBLIC_ANNOUNCEMENT_KEYS = (
    "id",
    "news_id",
    "announcement_id",
    "ts_code",
    "stock_name",
    "announcement_type",
    "title",
    "key_points",
    "metrics",
    "risk_level",
    "parsed_at",
)
_PUBLIC_METRIC_ARRAY_PATTERNS = {
    "amounts": re.compile(r"^[\d,.]+(?:万|亿)?元$"),
    "percentages": re.compile(r"^[-+]?\d+(?:\.\d+)?%$"),
    "shares": re.compile(r"^[\d,.]+(?:万|亿)?股$"),
    "dates": re.compile(r"^(?:\d{4}年\d{1,2}月\d{1,2}日|\d{4}-\d{1,2}-\d{1,2})$"),
}
_PUBLIC_METRIC_NUMBERS = (
    "dividend_ratio",
    "yield_pct",
    "revenue_yoy",
    "profit_yoy",
    "amount",
)
_PUBLIC_PARSE_STATUSES = {
    "parsed",
    "metadata_only",
    "no_pdf_url",
    "empty_text",
    "download_failed",
    "parser_unavailable",
    "parse_failed",
}
_PUBLIC_PAGE_COUNTS = ("page_count", "parsed_pages")
_INVALID_PUBLIC_METRIC = object()


def parse_and_store_announcement(
    news: dict[str, Any],
    *,
    parse_mode: str = "full",
    full_pdf_policy: str = "all",
    min_full_score: int = 70,
    recent_days: int = 90,
) -> dict[str, Any] | None:
    if (news.get("source") or "") != "cninfo":
        return None
    insight = parse_announcement(
        news,
        parse_mode=parse_mode,
        full_pdf_policy=full_pdf_policy,
        min_full_score=min_full_score,
        recent_days=recent_days,
    )
    upsert_announcement_insight_pg(insight, news)
    return insight


def parse_announcement(
    news: dict[str, Any],
    *,
    parse_mode: str = "full",
    full_pdf_policy: str = "all",
    min_full_score: int = 70,
    recent_days: int = 90,
) -> dict[str, Any]:
    title = str(news.get("title") or "")
    summary = str(news.get("summary") or "")
    content = str(news.get("content") or "")
    base_text = " ".join([title, summary, content])
    preliminary_type = _guess_type(base_text)
    value = _score_announcement_value(
        news,
        base_text,
        preliminary_type,
        recent_days=max(1, int(recent_days or 90)),
    )
    parse_depth = _resolve_parse_depth(
        parse_mode=parse_mode,
        full_pdf_policy=full_pdf_policy,
        value_score=int(value["value_score"]),
        min_full_score=max(0, int(min_full_score or 70)),
    )
    pdf_result = _extract_pdf_body(news) if parse_depth == "full" else _metadata_only_pdf_result(news)
    body_text = str(pdf_result.get("text") or "")
    text = " ".join([base_text, body_text])
    announcement_type = _guess_type(text)
    risk_level = _risk_level(text, announcement_type)
    metrics = _extract_metrics(text)
    evidence = _evidence_snippets(text, metrics)
    metrics.update(
        {
            "parse_status": pdf_result.get("status"),
            "pdf_url": pdf_result.get("pdf_url"),
            "pdf_path": pdf_result.get("path"),
            "parser": pdf_result.get("parser"),
            "parser_available": pdf_result.get("parser_available"),
            "page_count": pdf_result.get("page_count"),
            "parsed_pages": pdf_result.get("parsed_pages"),
            "text_chars": len(body_text),
            "evidence_snippets": evidence,
            "parse_error": pdf_result.get("error"),
            "warnings": pdf_result.get("warnings") or [],
            "parse_depth": parse_depth,
            "value_score": value["value_score"],
            "value_tier": value["value_tier"],
            "score_reasons": value["score_reasons"],
            "pdf_required": parse_depth == "full",
            "full_pdf_policy": full_pdf_policy,
        }
    )
    key_points = _key_points(text, announcement_type, metrics)
    if pdf_result.get("status"):
        key_points.append(f"parse_status={pdf_result.get('status')}")
    key_points.append(f"value_tier={value['value_tier']}")
    return {
        "news_id": news.get("id"),
        "announcement_id": news.get("announcement_id") or _extract_announcement_id(text),
        "ts_code": news.get("related_ts_codes") or news.get("ts_code"),
        "stock_name": _extract_stock_name(summary) or news.get("stock_name"),
        "announcement_type": announcement_type,
        "title": title,
        "key_points": _unique(key_points)[:10],
        "metrics": metrics,
        "risk_level": risk_level,
    }


def list_announcement_insights(ts_code: str, *, limit: int = 20) -> list[dict[str, Any]]:
    rows = list_announcement_insights_pg(ts_code, limit=limit)
    for row in rows:
        row["key_points"] = _parse_json(row.get("key_points"), [])
        row["metrics"] = _parse_json(row.get("metrics"), {})
    return rows


def project_public_announcement_insight(row: dict[str, Any]) -> dict[str, Any]:
    """Copy one internal insight into the strict K-29 public shape."""
    projected = {key: row.get(key) for key in _PUBLIC_ANNOUNCEMENT_KEYS}
    key_points = row.get("key_points")
    projected["key_points"] = (
        list(key_points)
        if isinstance(key_points, list) and all(isinstance(item, str) for item in key_points)
        else None
    )
    projected["metrics"] = _project_public_announcement_metrics(row.get("metrics"))
    return projected


def list_public_announcement_insights(ts_code: str, *, limit: int = 20) -> list[dict[str, Any]]:
    """Public list view; the internal list and its diagnostic metrics remain intact."""
    return [
        project_public_announcement_insight(row)
        for row in list_announcement_insights(ts_code, limit=limit)
    ]


def _project_public_announcement_metrics(value: Any) -> dict[str, Any]:
    metrics = value if isinstance(value, dict) else _parse_json(value, {})
    if not isinstance(metrics, dict):
        return {}
    projected: dict[str, Any] = {}
    for key, pattern in _PUBLIC_METRIC_ARRAY_PATTERNS.items():
        items = metrics.get(key)
        if (
            isinstance(items, list)
            and all(isinstance(item, str) and pattern.fullmatch(item.strip()) for item in items)
        ):
            projected[key] = list(items)
    for key in _PUBLIC_METRIC_NUMBERS:
        number = _public_metric_number(metrics.get(key))
        if number is not _INVALID_PUBLIC_METRIC:
            projected[key] = number
    parse_status = metrics.get("parse_status")
    if isinstance(parse_status, str) and parse_status in _PUBLIC_PARSE_STATUSES:
        projected["parse_status"] = parse_status
    for key in _PUBLIC_PAGE_COUNTS:
        count = metrics.get(key)
        if type(count) is int and count >= 0:
            projected[key] = count
    return projected


def _public_metric_number(value: Any) -> int | float | object:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return _INVALID_PUBLIC_METRIC
    number = float(value)
    if not math.isfinite(number):
        return _INVALID_PUBLIC_METRIC
    return value if isinstance(value, (int, float)) else number


def ensure_report_announcement_insights(
    ts_code: str,
    *,
    days: int = 365,
    scan_limit: int = 40,
    max_full_fetch: int = 3,
    max_light_fill: int = 12,
    min_full_score: int = 70,
    recent_days: int = 90,
) -> dict[str, Any]:
    """Prepare announcement insights for one stock report without a full-market backfill.

    The report path should not silently skip important announcements just because
    historical PDF binaries were purged. This function fetches only current
    stock, recent, high-value missing/full gaps from the original pdf_url.
    """
    code = str(ts_code or "").strip().upper()
    candidates = _list_report_announcement_candidates(
        code,
        days=max(1, int(days or 365)),
        limit=max(1, int(scan_limit or 40)),
    )
    full_fetched: list[dict[str, Any]] = []
    light_filled: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    full_budget = max(0, int(max_full_fetch or 0))
    light_budget = max(0, int(max_light_fill or 0))

    for row in candidates:
        news = _candidate_news(row)
        existing_metrics = _metadata_dict(row.get("insight_metrics"))
        existing_depth = str(existing_metrics.get("parse_depth") or "").lower()
        existing_status = str(existing_metrics.get("parse_status") or "").lower()
        has_full = existing_depth == "full" or (not existing_depth and existing_status == "parsed")
        if has_full:
            skipped.append(_candidate_summary(row, reason="already_full"))
            continue

        preview = parse_announcement(
            news,
            parse_mode="light",
            full_pdf_policy="none",
            min_full_score=min_full_score,
            recent_days=recent_days,
        )
        metrics = preview.get("metrics") or {}
        score = int(metrics.get("value_score") or 0)
        summary = _candidate_summary(
            row,
            reason="high_value" if score >= int(min_full_score) else "light_only",
            value_score=score,
            value_tier=metrics.get("value_tier"),
        )
        try:
            if score >= int(min_full_score) and len(full_fetched) < full_budget:
                insight = parse_and_store_announcement(
                    news,
                    parse_mode="full",
                    full_pdf_policy="all",
                    min_full_score=min_full_score,
                    recent_days=recent_days,
                )
                parsed_metrics = (insight or {}).get("metrics") or {}
                full_fetched.append(
                    {
                        **summary,
                        "parse_depth": parsed_metrics.get("parse_depth"),
                        "parse_status": parsed_metrics.get("parse_status"),
                        "pdf_url": parsed_metrics.get("pdf_url"),
                    }
                )
            elif row.get("insight_id") is None and len(light_filled) < light_budget:
                upsert_announcement_insight_pg(preview, news)
                light_filled.append(summary)
            else:
                skipped.append(summary)
        except Exception as exc:  # noqa: BLE001
            errors.append({**summary, "error": str(exc)[:300]})

    return {
        "ts_code": code,
        "days": int(days),
        "scan_limit": int(scan_limit),
        "candidate_count": len(candidates),
        "min_full_score": int(min_full_score),
        "max_full_fetch": full_budget,
        "max_light_fill": light_budget,
        "full_fetched_count": len(full_fetched),
        "light_filled_count": len(light_filled),
        "skipped_count": len(skipped),
        "error_count": len(errors),
        "full_fetched": full_fetched,
        "light_filled": light_filled,
        "skipped": skipped[:12],
        "errors": errors[:8],
        "note": "report-time auto fetch; high-value gaps are fetched from pdf_url, low-value gaps use light insight",
    }


def backfill_announcement_insights(
    *,
    ts_code: str | None = None,
    limit: int = 200,
    workers: int | None = None,
    parse_mode: str = "light_first",
    full_pdf_policy: str = "high_value_only",
    min_full_score: int = 70,
    recent_days: int = 90,
    run_until_empty: bool = False,
    max_rounds: int = 1,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    batch_limit = max(1, int(limit))
    max_rounds = max(1, int(max_rounds or 1))
    if not run_until_empty:
        max_rounds = 1
    group_key = _announcement_group_key(
        ts_code=ts_code,
        limit=batch_limit,
        task_run_id=task_run_id,
        parse_mode=parse_mode,
        full_pdf_policy=full_pdf_policy,
        min_full_score=min_full_score,
    )
    worker_count = 1 if workers is None else max(1, min(int(workers), 8))
    claim_limit = max(worker_count, worker_count * 4)
    prepared_batches: list[dict[str, Any]] = []
    planned_units = 0
    after_news_id: int | None = None
    round_units_count = 0

    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        unit_id = int(unit["id"])
        metadata = _metadata_dict(unit.get("metadata"))
        news = metadata.get("news") if isinstance(metadata.get("news"), dict) else {}
        news_id = news.get("id") or unit.get("entity_id")
        try:
            if not news:
                raise ValueError("announcement unit missing news metadata")
            insight = parse_and_store_announcement(
                news,
                parse_mode=parse_mode,
                full_pdf_policy=full_pdf_policy,
                min_full_score=min_full_score,
                recent_days=recent_days,
            )
            entry = {
                "news_id": news_id,
                "postgres_news_id": news.get("postgres_news_id"),
                "title": news.get("title"),
                "ok": True,
                "parsed": 1 if insight else 0,
                "announcement_type": (insight or {}).get("announcement_type"),
                "risk_level": (insight or {}).get("risk_level"),
                "parse_depth": ((insight or {}).get("metrics") or {}).get("parse_depth"),
                "value_score": ((insight or {}).get("metrics") or {}).get("value_score"),
            }
            mark_unit_ok(unit_id, rows_fetched=1, rows_written=entry["parsed"], metadata={"result": entry})
        except Exception as exc:  # noqa: BLE001
            entry = {"news_id": news_id, "ok": False, "error": str(exc)[:300]}
            mark_unit_failed(
                unit_id,
                error_code=type(exc).__name__,
                error_summary=str(exc)[:1000],
                metadata={"result": entry},
            )
        return entry

    def run_light_batch(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        upsert_items: list[tuple[dict[str, Any], dict[str, Any]]] = []
        metadata_by_unit_id: dict[int, dict[str, Any]] = {}
        ok_unit_ids: list[int] = []
        for unit in units:
            unit_id = int(unit["id"])
            metadata = _metadata_dict(unit.get("metadata"))
            news = metadata.get("news") if isinstance(metadata.get("news"), dict) else {}
            news_id = news.get("id") or unit.get("entity_id")
            try:
                if not news:
                    raise ValueError("announcement unit missing news metadata")
                insight = parse_announcement(
                    news,
                    parse_mode="light",
                    full_pdf_policy="none",
                    min_full_score=min_full_score,
                    recent_days=recent_days,
                )
                upsert_items.append((insight, news))
                entry = {
                    "news_id": news_id,
                    "postgres_news_id": news.get("postgres_news_id"),
                    "title": news.get("title"),
                    "ok": True,
                    "parsed": 1,
                    "announcement_type": insight.get("announcement_type"),
                    "risk_level": insight.get("risk_level"),
                    "parse_depth": (insight.get("metrics") or {}).get("parse_depth"),
                    "value_score": (insight.get("metrics") or {}).get("value_score"),
                }
                ok_unit_ids.append(unit_id)
                metadata_by_unit_id[unit_id] = {"result": entry}
            except Exception as exc:  # noqa: BLE001
                entry = {"news_id": news_id, "ok": False, "error": str(exc)[:300]}
                mark_unit_failed(
                    unit_id,
                    error_code=type(exc).__name__,
                    error_summary=str(exc)[:1000],
                    metadata={"result": entry},
                )
            entries.append(entry)
        if upsert_items:
            bulk_upsert_announcement_insights_pg(upsert_items)
        if ok_unit_ids:
            mark_units_ok_bulk(ok_unit_ids, rows_fetched=1, rows_written=1, metadata_by_unit_id=metadata_by_unit_id)
        return entries

    # Thin shell over run_unit_replan_loop's round-outer + claim-drain skeleton
    # (CONSOLIDATE-001 P3f-1). plan_round re-fetches the next candidate window (own cursor)
    # + prepares; on_round_prepared emits the "prepared" progress after the per-round reclaim;
    # process_batch runs each claimed batch via the light bulk path (run_light_batch →
    # mark_units_ok_bulk) or the per-unit pool (run_one self-marks). reclaim=each_round; the
    # summary stays here. 性能铁律: round count, claim limit (=worker_count*4), each-round
    # reclaim, the round-termination (claimed==0 and no fresh inserts / not run_until_empty)
    # are transcribed verbatim.
    def plan_round() -> dict[str, Any]:
        nonlocal after_news_id, planned_units, round_units_count
        rows = list_unparsed_announcement_news_pg(
            ts_code=ts_code,
            limit=batch_limit,
            exclude_group_key=group_key,
            after_news_id=after_news_id,
        )
        if not rows:
            return {"has_rows": False}
        row_ids = [
            int(row.get("postgres_news_id") or row.get("id"))
            for row in rows
            if row.get("postgres_news_id") is not None or row.get("id") is not None
        ]
        if row_ids:
            after_news_id = max(row_ids)
        units = _announcement_units(group_key=group_key, rows=rows)
        planned_units += len(units)
        round_units_count = len(units)
        prepared = prepare_sync_units(group_key=group_key, units=units, task_run_id=task_run_id)
        prepared_batches.append(prepared)
        return {"has_rows": True, "inserted": int(prepared.get("inserted") or 0)}

    def on_round_prepared() -> None:
        if progress_callback is not None:
            counts = unit_status_counts(group_key)
            done = counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0)
            progress_callback(done, sum(counts.values()) or round_units_count, "announcement units prepared")

    def process_batch(claimed: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if _is_light_only_backfill(parse_mode=parse_mode, full_pdf_policy=full_pdf_policy):
            batch_results = run_light_batch(claimed)
        elif worker_count <= 1:
            batch_results = [run_one(unit) for unit in claimed]
        else:
            batch_results = []
            with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="announcement-insights-units") as executor:
                futures = {executor.submit(run_one, unit): unit for unit in claimed}
                for future in as_completed(futures):
                    batch_results.append(future.result())
        if progress_callback is not None:
            counts = unit_status_counts(group_key)
            processed = counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0)
            progress_callback(processed, sum(counts.values()), "announcement units running")
        return batch_results

    outcome = run_unit_replan_loop(
        group_key=group_key,
        plan_round=plan_round,
        process_batch=process_batch,
        claim_limit=claim_limit,
        max_rounds=max_rounds,
        run_until_empty=run_until_empty,
        reclaim="each_round",
        reclaim_stale_minutes=60,
        cancel_check=cancel_check,
        on_round_prepared=on_round_prepared,
        task_run_id=task_run_id,
    )
    results = outcome.results
    rounds = outcome.rounds
    reclaimed_total = outcome.reclaimed
    cancelled = outcome.cancelled

    final_counts = unit_status_counts(group_key)
    errors = [item for item in results if not item.get("ok")]
    return {
        "checked": planned_units,
        "processed": final_counts.get("OK", 0) + final_counts.get("FAILED", 0) + final_counts.get("SKIPPED", 0),
        "parsed": final_counts.get("OK", 0),
        "errors": errors[:20],
        "cancelled": cancelled or bool(final_counts.get("PENDING", 0) or final_counts.get("RUNNING", 0)),
        "group_key": group_key,
        "planned_units": planned_units,
        "prepared": prepared_batches[-1] if prepared_batches else {"group_key": group_key, "planned": 0, "inserted": 0, "counts": final_counts},
        "prepared_batches": prepared_batches[-10:],
        "reclaimed_stale_units": reclaimed_total,
        "unit_status_counts": final_counts,
        "parallel_workers": worker_count,
        "parse_mode": parse_mode,
        "full_pdf_policy": full_pdf_policy,
        "min_full_score": int(min_full_score),
        "recent_days": int(recent_days),
        "run_until_empty": run_until_empty,
        "rounds": rounds,
        "batch_limit": batch_limit,
        "sample": results[:20],
    }


def upgrade_high_value_announcement_full_insights(
    *,
    limit: int = 200,
    workers: int = 4,
    min_full_score: int = 90,
    recent_days: int = 90,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Upgrade recent high-value light announcement insights to full PDF insights.

    Failed PDF downloads/parses deliberately do not overwrite the existing light
    insight. The full insight is persisted only after a successful PDF parse.
    """
    batch_limit = max(1, int(limit))
    worker_count = max(1, min(int(workers or 1), 4))
    rows = _list_high_value_light_announcement_candidates(
        limit=batch_limit,
        min_full_score=min_full_score,
        recent_days=recent_days,
    )
    group_key = _announcement_full_upgrade_group_key(
        limit=batch_limit,
        task_run_id=task_run_id,
        min_full_score=min_full_score,
        recent_days=recent_days,
    )
    units = _announcement_full_upgrade_units(group_key=group_key, rows=rows)
    prepared = prepare_sync_units(group_key=group_key, units=units, task_run_id=task_run_id)
    reclaimed = reclaim_stale_units(group_key=group_key, stale_minutes=60)
    details: list[dict[str, Any]] = []
    cancelled = False
    if progress_callback is not None:
        counts = unit_status_counts(group_key)
        progress_callback(
            counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0),
            sum(counts.values()) or len(units),
            "announcement full upgrade units prepared",
        )

    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        unit_id = int(unit["id"])
        metadata = _metadata_dict(unit.get("metadata"))
        row = metadata.get("candidate") if isinstance(metadata.get("candidate"), dict) else {}
        news = metadata.get("news") if isinstance(metadata.get("news"), dict) else {}
        news_id = news.get("id") or row.get("postgres_news_id") or unit.get("entity_id")
        try:
            if not news:
                raise ValueError("announcement full upgrade unit missing news metadata")
            insight = parse_announcement(
                news,
                parse_mode="full",
                full_pdf_policy="all",
                min_full_score=min_full_score,
                recent_days=recent_days,
            )
            metrics = insight.get("metrics") or {}
            status = str(metrics.get("parse_status") or "")
            text_chars = int(metrics.get("text_chars") or 0)
            if status != "parsed" or text_chars <= 0:
                raise RuntimeError(f"full PDF parse did not produce text: status={status or 'unknown'}")
            upsert_announcement_insight_pg(insight, news)
            entry = {
                "news_id": news_id,
                "ts_code": row.get("related_ts_codes") or row.get("ts_code"),
                "title": news.get("title"),
                "ok": True,
                "parse_status": status,
                "text_chars": text_chars,
                "page_count": metrics.get("page_count"),
                "value_score": metrics.get("value_score"),
            }
            mark_unit_ok(unit_id, rows_fetched=1, rows_written=1, metadata={"result": entry})
        except Exception as exc:  # noqa: BLE001
            entry = {
                "news_id": news_id,
                "ts_code": row.get("related_ts_codes") or row.get("ts_code"),
                "title": news.get("title"),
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

    while True:
        if cancel_check is not None and cancel_check():
            cancelled = True
            break
        claimed = claim_sync_units(group_key=group_key, limit=worker_count, task_run_id=task_run_id)
        if not claimed:
            break
        if worker_count <= 1:
            batch_details = [run_one(unit) for unit in claimed]
        else:
            batch_details = []
            with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="announcement-full-upgrade") as executor:
                futures = {executor.submit(run_one, unit): unit for unit in claimed}
                for future in as_completed(futures):
                    batch_details.append(future.result())
        details.extend(batch_details)
        if progress_callback is not None:
            counts = unit_status_counts(group_key)
            processed = counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0)
            progress_callback(processed, sum(counts.values()), "announcement full upgrade units running")

    final_counts = unit_status_counts(group_key)
    errors = [item for item in details if not item.get("ok")]
    return {
        "checked": len(units),
        "upgraded": final_counts.get("OK", 0),
        "failed": final_counts.get("FAILED", 0),
        "skipped": final_counts.get("SKIPPED", 0),
        "cancelled": cancelled or bool(final_counts.get("PENDING", 0) or final_counts.get("RUNNING", 0)),
        "group_key": group_key,
        "prepared": prepared,
        "reclaimed_stale_units": reclaimed,
        "unit_status_counts": final_counts,
        "parallel_workers": worker_count,
        "min_full_score": int(min_full_score),
        "recent_days": int(recent_days),
        "sample": details[:20],
        "errors": errors[:20],
    }



def _cleanup_cninfo_pdf_candidate(path: str | None, state: dict[str, Any]) -> None:
    if not path or not bool(state.get("created")):
        return
    try:
        resolve_project_path(path).unlink(missing_ok=True)
    finally:
        identity = str(state.get("resource_identity") or "")
        if identity:
            invalidate_pdf_resource_cache("cninfo", identity, "download")


def _extract_pdf_body(news: dict[str, Any], *, max_pages: int = 8, max_chars: int = 25_000) -> dict[str, Any]:
    pdf_url = normalize_cninfo_pdf_url(news.get("url"))
    if not pdf_url or ".pdf" not in pdf_url.lower():
        return {
            "status": "no_pdf_url",
            "pdf_url": pdf_url,
            "path": None,
            "parser": None,
            "parser_available": None,
            "text": "",
            "warnings": [],
        }
    announcement_id = news.get("announcement_id") or _extract_announcement_id(
        " ".join(str(news.get(k) or "") for k in ("summary", "content", "url"))
    )
    candidate_state: dict[str, Any] = {}
    saved_path: str | None = None
    try:
        saved_path = download_cninfo_pdf(
            pdf_url,
            announcement_id=announcement_id,
            _candidate_state=candidate_state,
        )
    except BaseException as exc:
        _cleanup_cninfo_pdf_candidate(
            str(candidate_state.get("path") or "") or None,
            candidate_state,
        )
        if not isinstance(exc, Exception):
            raise
        logger.warning("cninfo PDF download failed news_id=%s url=%s: %s", news.get("id"), pdf_url, exc)
        return {
            "status": "download_failed",
            "pdf_url": pdf_url,
            "path": None,
            "parser": "pypdf",
            "parser_available": None,
            "text": "",
            "error": "PDF download failed",
            "warnings": [],
        }

    try:
        parsed = parse_pdf_isolated(
            resolve_project_path(saved_path),
            max_pages=max_pages,
            max_chars=max_chars,
        )
    except PdfParserUnavailable:
        _cleanup_cninfo_pdf_candidate(saved_path, candidate_state)
        return {
            "status": "parser_unavailable",
            "pdf_url": pdf_url,
            "path": saved_path,
            "parser": "pypdf",
            "parser_available": False,
            "text": "",
            "error": "PDF parser is unavailable",
            "warnings": ["pypdf not installed or unavailable"],
        }
    except PdfProcessingError as exc:
        _cleanup_cninfo_pdf_candidate(saved_path, candidate_state)
        logger.warning("cninfo PDF parse failed news_id=%s", news.get("id"))
        return {
            "status": "parse_failed",
            "pdf_url": pdf_url,
            "path": saved_path,
            "parser": "pypdf",
            "parser_available": True,
            "text": "",
            "error": str(exc),
            "warnings": [],
        }
    except BaseException:
        _cleanup_cninfo_pdf_candidate(saved_path, candidate_state)
        raise

    archive_identity = f"{announcement_id or pdf_url}|{resolve_project_path(saved_path).resolve()}"
    asset: dict[str, Any] | None = None

    def archive() -> dict[str, Any]:
        return store_file(
            saved_path,
            object_type="announcement_pdf",
            retention_days=3650,
            metadata={"source": "cninfo", "news_id": news.get("id"), "pdf_url": pdf_url},
        )

    try:
        asset = load_pdf_resource_singleflight(
            "cninfo",
            archive_identity,
            "archive",
            archive,
        )
    except BaseException as exc:
        _cleanup_cninfo_pdf_candidate(saved_path, candidate_state)
        if not isinstance(exc, Exception):
            raise
        logger.warning("announcement object registration failed news_id=%s path=%s: %s", news.get("id"), saved_path, exc)
    if asset is not None and news.get("id") is not None:
        try:
            load_pdf_resource_singleflight(
                "cninfo",
                f"{archive_identity}|news:{int(news['id'])}",
                "news_ref",
                lambda: register_news_object_ref(
                    news_id=int(news["id"]),
                    asset_id=int(asset["id"]),
                    object_type="announcement_pdf",
                    object_path=str(asset["object_path"]),
                    storage_backend=str(asset["storage_backend"]),
                    content_hash=str(asset.get("content_hash") or ""),
                    byte_size=int(asset.get("byte_size") or 0),
                    metadata={"source": "cninfo", "pdf_url": pdf_url, "legacy_path": saved_path},
                ),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("announcement object ref registration failed news_id=%s: %s", news.get("id"), exc)
    return {
        "status": "parsed" if parsed.get("text") else "empty_text",
        "pdf_url": pdf_url,
        "path": saved_path,
        **parsed,
    }
