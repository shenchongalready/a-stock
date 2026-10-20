"""PIT data foundations for Barra/CNE-style research inputs.

This module stages data prerequisites only: historical index constituents and,
in later phases, PIT industry membership. It does not build a risk model.
"""
from __future__ import annotations

import json
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import execute, fetch_all, session_scope
from src.infrastructure.tushare_client import TushareClient
from src.services.ops import config_service
from src.repositories import pit_data_repository
from src.services.data_sync.data_sync_unit_service import (
    claim_sync_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.account.attribution_input_version_service import (
    INDEX_CONSTITUENTS_DOMAIN,
    finalize_input_generation_in_session,
)
from src.utils.dates import flexible_date_value as _date_value


INDEX_CONSTITUENT_DATASET = "index_constituents"
INDEX_CONSTITUENT_TASK_GROUP = "data-foundation:index-constituents"
DEFAULT_INDEX_CODES = ("000300.SH", "000905.SH", "000906.SH", "000852.SH")
INDEX_WEIGHT_SOURCE = "tushare:index_weight"
INDUSTRY_MEMBERSHIP_DATASET = "industry_membership"
INDUSTRY_MEMBERSHIP_TASK_GROUP = "data-foundation:industry-membership"
INDUSTRY_CLASSIFICATION_SOURCE = "tushare:index_classify"
INDUSTRY_MEMBERSHIP_SOURCE = "tushare:index_member_all"
INDUSTRY_MEMBER_PAGE_SIZE = 3000
INDUSTRY_MEMBER_MAX_PAGES = 100


def constituents_as_of(index_code: str, as_of: date | str) -> list[dict[str, Any]]:
    return pit_data_repository.constituents_as_of(index_code, as_of)


def industry_as_of(ts_code: str, as_of: date | str, level: int = 1) -> dict[str, Any] | None:
    return pit_data_repository.industry_as_of(ts_code, as_of, level=level)


def prepare_index_constituent_units(
    *,
    index_codes: list[str] | None = None,
    start_date: date | str,
    end_date: date | str,
    task_run_id: int | None = None,
) -> dict[str, Any]:
    start = _date_value(start_date)
    end = _date_value(end_date)
    if start is None or end is None or start > end:
        raise ValueError("invalid index constituent backfill date range")
    codes = [_normalize_code(code) for code in (index_codes or list(DEFAULT_INDEX_CODES))]
    units: list[dict[str, Any]] = []
    for code in codes:
        for month_start, month_end in _month_windows(start, end):
            units.append(
                {
                    "dataset": INDEX_CONSTITUENT_DATASET,
                    "provider": "tushare",
                    "entity_type": "index_code",
                    "entity_id": code,
                    "window_start": month_start,
                    "window_end": month_end,
                    "idempotency_key": (
                        f"data-foundation:index-constituents:{code}:{month_start.strftime('%Y%m')}"
                    ),
                    "metadata": {"source": INDEX_WEIGHT_SOURCE},
                }
            )
    return prepare_sync_units(group_key=INDEX_CONSTITUENT_TASK_GROUP, units=units, task_run_id=task_run_id)


def prepare_industry_membership_units(
    *,
    industry_codes: list[str],
    start_date: date | str,
    end_date: date | str,
    task_run_id: int | None = None,
) -> dict[str, Any]:
    start = _date_value(start_date)
    end = _date_value(end_date)
    if start is None or end is None or start > end:
        raise ValueError("invalid industry membership backfill date range")
    units = [
        {
            "dataset": INDUSTRY_MEMBERSHIP_DATASET,
            "provider": "tushare",
            "entity_type": "industry_code",
            "entity_id": _normalize_code(code),
            "window_start": start,
            "window_end": end,
            "idempotency_key": (
                f"data-foundation:industry-membership:{_normalize_code(code)}:{start.strftime('%Y%m%d')}:{end.strftime('%Y%m%d')}"
            ),
            "metadata": {"source": INDUSTRY_MEMBERSHIP_SOURCE},
        }
        for code in industry_codes
        if _normalize_code(code)
    ]
    return prepare_sync_units(group_key=INDUSTRY_MEMBERSHIP_TASK_GROUP, units=units, task_run_id=task_run_id)


def run_index_constituent_backfill(
    *,
    index_codes: list[str] | None = None,
    start_date: date | str,
    end_date: date | str,
    max_units: int = 1,
    task_run_id: int | None = None,
    client: TushareClient | None = None,
) -> dict[str, Any]:
    prepared = prepare_index_constituent_units(
        index_codes=index_codes,
        start_date=start_date,
        end_date=end_date,
        task_run_id=task_run_id,
    )
    api = client or config_service.make_system_tushare_client(timeout=60)
    claimed = claim_sync_units(
        group_key=INDEX_CONSTITUENT_TASK_GROUP,
        limit=max(1, int(max_units)),
        task_run_id=task_run_id,
    )
    results: list[dict[str, Any]] = []
    rebuilt: set[str] = set()
    for unit in claimed:
        unit_id = int(unit["id"])
        index_code = _normalize_code(str(unit["entity_id"]))
        window_start = _date_value(unit.get("window_start"))
        window_end = _date_value(unit.get("window_end"))
        if window_start is None or window_end is None:
            mark_unit_failed(unit_id, error_code="INVALID_WINDOW", error_summary="missing unit window")
            results.append({"unit_id": unit_id, "index_code": index_code, "ok": False, "error": "missing unit window"})
            continue
        try:
            raw_rows = fetch_index_weight_rows(api, index_code=index_code, start_date=window_start, end_date=window_end)
            normalized = normalize_index_weight_rows(raw_rows, index_code=index_code)
            written = upsert_index_constituent_rows(normalized)
            rebuild_index_constituent_intervals(index_code)
            rebuilt.add(index_code)
            mark_unit_ok(
                unit_id,
                rows_fetched=len(raw_rows),
                rows_written=written,
                metadata={"index_code": index_code, "window_start": window_start, "window_end": window_end},
            )
            results.append(
                {
                    "unit_id": unit_id,
                    "index_code": index_code,
                    "window_start": str(window_start),
                    "window_end": str(window_end),
                    "rows_fetched": len(raw_rows),
                    "rows_written": written,
                    "ok": True,
                }
            )
        except Exception as exc:  # noqa: BLE001 - task unit records failure and continues
            mark_unit_failed(
                unit_id,
                error_code=exc.__class__.__name__[:80],
                error_summary=str(exc)[:1000],
                metadata={"index_code": index_code, "window_start": window_start, "window_end": window_end},
            )
            results.append(
                {
                    "unit_id": unit_id,
                    "index_code": index_code,
                    "window_start": str(window_start),
                    "window_end": str(window_end),
                    "ok": False,
                    "error": str(exc)[:300],
                }
            )
    return {
        "prepared": prepared,
        "claimed": len(claimed),
        "processed": len(results),
        "ok": sum(1 for item in results if item.get("ok")),
        "failed": sum(1 for item in results if not item.get("ok")),
        "rebuilt_indexes": sorted(rebuilt),
        "unit_counts": unit_status_counts(INDEX_CONSTITUENT_TASK_GROUP),
        "results": results,
    }


def run_industry_pit_backfill(
    *,
    industry_codes: list[str] | None = None,
    start_date: date | str,
    end_date: date | str,
    max_units: int = 1,
    task_run_id: int | None = None,
    client: TushareClient | None = None,
) -> dict[str, Any]:
    api = client or config_service.make_system_tushare_client(timeout=60)
    classification_rows = normalize_industry_classification_rows(fetch_industry_classification_rows(api))
    classification_written = upsert_industry_classification_rows(classification_rows)
    codes = [_normalize_code(code) for code in (industry_codes or [row["industry_code"] for row in classification_rows])]
    prepared = prepare_industry_membership_units(
        industry_codes=codes,
        start_date=start_date,
        end_date=end_date,
        task_run_id=task_run_id,
    )
    claimed = claim_sync_units(
        group_key=INDUSTRY_MEMBERSHIP_TASK_GROUP,
        limit=max(1, int(max_units)),
        task_run_id=task_run_id,
    )
    by_code = {row["industry_code"]: row for row in classification_rows}
    results: list[dict[str, Any]] = []
    for unit in claimed:
        unit_id = int(unit["id"])
        industry_code = _normalize_code(str(unit["entity_id"]))
        classification = by_code.get(industry_code)
        window_start = _date_value(unit.get("window_start"))
        window_end = _date_value(unit.get("window_end"))
        if window_start is None or window_end is None:
            mark_unit_failed(unit_id, error_code="INVALID_WINDOW", error_summary="missing unit window")
            results.append({"unit_id": unit_id, "industry_code": industry_code, "ok": False, "error": "missing unit window"})
            continue
        try:
            raw_rows = fetch_industry_member_rows(
                api,
                industry_code=industry_code,
                level=_int_or_none((classification or {}).get("level")),
                start_date=window_start,
                end_date=window_end,
            )
            normalized = normalize_industry_membership_rows(
                raw_rows,
                industry_code=industry_code,
                classification=classification,
            )
            written = upsert_industry_membership_rows(normalized)
            mark_unit_ok(
                unit_id,
                rows_fetched=len(raw_rows),
                rows_written=written,
                metadata={"industry_code": industry_code, "window_start": window_start, "window_end": window_end},
            )
            results.append(
                {
                    "unit_id": unit_id,
                    "industry_code": industry_code,
                    "window_start": str(window_start),
                    "window_end": str(window_end),
                    "rows_fetched": len(raw_rows),
                    "rows_written": written,
                    "ok": True,
                }
            )
        except Exception as exc:  # noqa: BLE001 - task unit records failure and continues
            mark_unit_failed(
                unit_id,
                error_code=exc.__class__.__name__[:80],
                error_summary=str(exc)[:1000],
                metadata={"industry_code": industry_code, "window_start": window_start, "window_end": window_end},
            )
            results.append(
                {
                    "unit_id": unit_id,
                    "industry_code": industry_code,
                    "window_start": str(window_start),
                    "window_end": str(window_end),
                    "ok": False,
                    "error": str(exc)[:300],
                }
            )
    return {
        "classification_written": classification_written,
        "prepared": prepared,
        "claimed": len(claimed),
        "processed": len(results),
        "ok": sum(1 for item in results if item.get("ok")),
        "failed": sum(1 for item in results if not item.get("ok")),
        "unit_counts": unit_status_counts(INDUSTRY_MEMBERSHIP_TASK_GROUP),
        "results": results,
    }


def fetch_index_weight_rows(
    client: TushareClient,
    *,
    index_code: str,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    return client._call_api(  # noqa: SLF001 - TushareClient owns rate limiting/telemetry here.
        "index_weight",
        index_code=_normalize_code(index_code),
        start_date=start_date,
        end_date=end_date,
        fields="index_code,con_code,trade_date,weight",
    )


def fetch_industry_classification_rows(client: TushareClient) -> list[dict[str, Any]]:
    return client._call_api(  # noqa: SLF001 - TushareClient owns rate limiting/telemetry here.
        "index_classify",
        src="SW2021",
        fields="index_code,industry_code,industry_name,name,level,parent_code",
    )


def fetch_industry_member_rows(
    client: TushareClient,
    *,
    industry_code: str,
    level: int | None = None,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    level_param = {1: "l1_code", 2: "l2_code", 3: "l3_code"}.get(int(level or 0), "index_code")
    for _page in range(INDUSTRY_MEMBER_MAX_PAGES):
        page = client._call_api(  # noqa: SLF001 - TushareClient owns rate limiting/telemetry here.
            "index_member_all",
            **{level_param: _normalize_code(industry_code)},
            start_date=start_date,
            end_date=end_date,
            limit=INDUSTRY_MEMBER_PAGE_SIZE,
            offset=offset,
            fields=(
                "l1_code,l1_name,l2_code,l2_name,l3_code,l3_name,"
                "ts_code,name,in_date,out_date,is_new"
            ),
        )
        rows.extend(page)
        if len(page) < INDUSTRY_MEMBER_PAGE_SIZE:
            return rows
        offset += INDUSTRY_MEMBER_PAGE_SIZE
    raise RuntimeError(f"index_member_all pagination did not converge for {industry_code}")


def normalize_index_weight_rows(rows: list[dict[str, Any]], *, index_code: str) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for row in rows:
        ts_code = _normalize_code(str(row.get("con_code") or row.get("ts_code") or ""))
        trade_date = _date_value(row.get("trade_date"))
        if not ts_code or trade_date is None:
            continue
        normalized.append(
            {
                "index_code": _normalize_code(str(row.get("index_code") or index_code)),
                "ts_code": ts_code,
                "snapshot_date": trade_date,
                "in_date": trade_date,
                "out_date": None,
                "weight": _decimal_or_none(row.get("weight")),
                "source": INDEX_WEIGHT_SOURCE,
                "metadata": {"raw_trade_date": row.get("trade_date")},
            }
        )
    return normalized


def normalize_industry_classification_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    raw_to_index = {
        _normalize_code(str(row.get("industry_code") or "")): _normalize_code(str(row.get("index_code") or ""))
        for row in rows
        if _normalize_code(str(row.get("industry_code") or "")) and _normalize_code(str(row.get("index_code") or ""))
    }
    for row in rows:
        code = _normalize_code(str(row.get("index_code") or row.get("industry_code") or ""))
        name = str(row.get("industry_name") or row.get("name") or "").strip()
        level = _int_or_none(row.get("level"))
        if not code or not name or level is None:
            continue
        raw_parent = _normalize_code(str(row.get("parent_code") or ""))
        parent_code = raw_to_index.get(raw_parent) or raw_parent or None
        if parent_code == "0":
            parent_code = None
        normalized.append(
            {
                "industry_code": code,
                "industry_name": name,
                "level": level,
                "parent_code": parent_code,
                "source": INDUSTRY_CLASSIFICATION_SOURCE,
                "metadata": {"raw": row},
            }
        )
    return normalized


def normalize_industry_membership_rows(
    rows: list[dict[str, Any]],
    *,
    industry_code: str,
    classification: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    code = _normalize_code(industry_code)
    level = _int_or_none((classification or {}).get("level"))
    industry_name = (classification or {}).get("industry_name")
    for row in rows:
        ts_code = _normalize_code(str(row.get("con_code") or row.get("ts_code") or ""))
        in_date = _date_value(row.get("in_date"))
        out_date = _date_value(row.get("out_date"))
        row_level = _int_or_none(row.get("level")) or level
        if not ts_code or in_date is None or row_level is None:
            continue
        level_code = _normalize_code(str(row.get(f"l{row_level}_code") or ""))
        level_name = str(row.get(f"l{row_level}_name") or "").strip()
        normalized.append(
            {
                "ts_code": ts_code,
                "industry_code": level_code or _normalize_code(str(row.get("industry_code") or row.get("index_code") or code)),
                "industry_name": str(level_name or row.get("industry_name") or row.get("index_name") or industry_name or "").strip()
                or None,
                "level": row_level,
                "in_date": in_date,
                "out_date": out_date,
                "source": INDUSTRY_MEMBERSHIP_SOURCE,
                "metadata": {"raw": row},
            }
        )
    return normalized


def upsert_index_constituent_rows(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    payload = [{**row, "metadata": json.dumps(row.get("metadata") or {}, ensure_ascii=False, default=str)} for row in rows]
    written = fetch_all(
        """
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(
                index_code text,
                ts_code text,
                snapshot_date date,
                in_date date,
                out_date date,
                weight numeric,
                source text,
                metadata jsonb
            )
        )
        INSERT INTO index_constituents (
            index_code, ts_code, snapshot_date, in_date, out_date, weight, source, metadata, updated_at
        )
        SELECT index_code, ts_code, snapshot_date, in_date, out_date, weight, source, COALESCE(metadata, '{}'::jsonb), now()
        FROM payload
        ON CONFLICT (index_code, ts_code, in_date, source) DO UPDATE SET
            snapshot_date = EXCLUDED.snapshot_date,
            out_date = EXCLUDED.out_date,
            weight = EXCLUDED.weight,
            metadata = EXCLUDED.metadata,
            updated_at = now()
        RETURNING id
        """,
        {"rows": json.dumps(payload, ensure_ascii=False, default=str)},
    )
    return len(written)


def upsert_industry_classification_rows(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    payload = [{**row, "metadata": json.dumps(row.get("metadata") or {}, ensure_ascii=False, default=str)} for row in rows]
    written = fetch_all(
        """
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(
                industry_code text,
                industry_name text,
                level integer,
                parent_code text,
                source text,
                metadata jsonb
            )
        )
        INSERT INTO industry_classification (
            industry_code, industry_name, level, parent_code, source, metadata, updated_at
        )
        SELECT industry_code, industry_name, level, parent_code, source, COALESCE(metadata, '{}'::jsonb), now()
        FROM payload
        ON CONFLICT (industry_code) DO UPDATE SET
            industry_name = EXCLUDED.industry_name,
            level = EXCLUDED.level,
            parent_code = EXCLUDED.parent_code,
            source = EXCLUDED.source,
            metadata = EXCLUDED.metadata,
            updated_at = now()
        RETURNING industry_code
        """,
        {"rows": json.dumps(payload, ensure_ascii=False, default=str)},
    )
    return len(written)


def upsert_industry_membership_rows(rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    payload = [{**row, "metadata": json.dumps(row.get("metadata") or {}, ensure_ascii=False, default=str)} for row in rows]
    written = fetch_all(
        """
        WITH payload AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS x(
                ts_code text,
                industry_code text,
                industry_name text,
                level integer,
                in_date date,
                out_date date,
                source text,
                metadata jsonb
            )
        )
        INSERT INTO industry_membership (
            ts_code, industry_code, industry_name, level, in_date, out_date, source, metadata, updated_at
        )
        SELECT ts_code, industry_code, industry_name, level, in_date, out_date, source, COALESCE(metadata, '{}'::jsonb), now()
        FROM payload
        ON CONFLICT (ts_code, industry_code, level, in_date, source) DO UPDATE SET
            industry_name = EXCLUDED.industry_name,
            out_date = EXCLUDED.out_date,
            metadata = EXCLUDED.metadata,
            updated_at = now()
        RETURNING id
        """,
        {"rows": json.dumps(payload, ensure_ascii=False, default=str)},
    )
    return len(written)


def rebuild_index_constituent_intervals(index_code: str) -> int:
    with session_scope() as session:
        row = session.execute(
            text(
                """
                WITH snapshot_dates AS (
                    SELECT index_code, in_date,
                           LEAD(in_date) OVER (
                               PARTITION BY index_code ORDER BY in_date
                           ) AS next_in_date
                    FROM (
                        SELECT DISTINCT index_code, in_date
                        FROM index_constituents
                        WHERE index_code = :index_code
                    ) d
                ),
                updated AS (
                    UPDATE index_constituents c
                    SET out_date = snapshot_dates.next_in_date,
                        updated_at = now()
                    FROM snapshot_dates
                    WHERE c.index_code = snapshot_dates.index_code
                      AND c.in_date = snapshot_dates.in_date
                      AND c.index_code = :index_code
                    RETURNING c.in_date
                )
                SELECT COUNT(*)::integer AS count, MAX(in_date)::date AS data_as_of
                FROM updated
                """
            ),
            {"index_code": _normalize_code(index_code)},
        ).mappings().one()
        finalize_input_generation_in_session(
            session,
            domain=INDEX_CONSTITUENTS_DOMAIN,
            data_as_of=row.get("data_as_of"),
        )
        return int(row.get("count") or 0)


def _month_windows(start: date, end: date) -> list[tuple[date, date]]:
    windows: list[tuple[date, date]] = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        last = date(cursor.year, cursor.month, monthrange(cursor.year, cursor.month)[1])
        windows.append((max(start, cursor), min(end, last)))
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    return windows


def _decimal_or_none(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    return Decimal(str(value))


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    text = str(value).strip().upper()
    if text.startswith("L") and text[1:].isdigit():
        text = text[1:]
    return int(text)


def _normalize_code(value: str) -> str:
    return str(value or "").strip().upper()
