from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from src.services.shared.ts_code import code_to_ts_code
from src.infrastructure.cache import cache_key, get_or_set_json, set_json
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_val
from src.services.data_sync.data_quality_gate_service import assess_required_datasets
from src.services.report.stock_report_input_service import stock_report_input_snapshot


REPORT_INPUT_SNAPSHOT_SCOPE = "stock"
REPORT_INPUT_QUERY_VERSION = "target_coverage_v3"
REPORT_INPUT_REDIS_TTL_SECONDS = 60
REPORT_INPUT_LIVE_FLOW_WINDOW_DAYS = 45

_CORE_COVERAGE_DATASETS = (
    ("daily", "ts_daily_quotes", "trade_date"),
    ("daily_basic", "ts_daily_basic", "trade_date"),
    ("adj_factors", "ts_adj_factors", "trade_date"),
)
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


class _AnchoredDate(date):
    """A date-compatible internal carrier for market-anchor trust evidence."""

    def __new__(cls, value: date, evidence: dict[str, Any]):
        instance = super().__new__(cls, value.year, value.month, value.day)
        instance.anchor_evidence = dict(evidence)
        return instance


def get_report_input_snapshot(
    ts_code: str,
    *,
    account_id: int | None = None,
    include_research: bool = True,
    include_live_flows: bool = False,
    force_refresh: bool = False,
) -> dict[str, Any]:
    code = _normalize_ts_code(ts_code)
    latest_trade_date = _latest_trade_date(code)
    anchor = _anchor_evidence(latest_trade_date)
    latest_trade_date = _plain_date(latest_trade_date)
    normalized_account_id = int(account_id or 0)
    target_gate = _target_input_quality_gate(
        ts_code=code,
        as_of=latest_trade_date,
        include_live_flows=include_live_flows,
        anchor=anchor,
    )
    target_version = _target_gate_version(target_gate)
    if force_refresh:
        return refresh_report_input_snapshot(
            code,
            account_id=normalized_account_id,
            include_research=include_research,
            include_live_flows=include_live_flows,
            latest_trade_date=latest_trade_date,
            target_gate=target_gate,
        )
    return get_or_set_json(
        _redis_key(
            ts_code=code,
            account_id=normalized_account_id,
            latest_trade_date=latest_trade_date,
            include_research=include_research,
            include_live_flows=include_live_flows,
            target_version=target_version,
        ),
        lambda: _load_snapshot(
            ts_code=code,
            account_id=normalized_account_id,
            latest_trade_date=latest_trade_date,
            include_research=include_research,
            include_live_flows=include_live_flows,
            target_version=target_version,
        )
        or refresh_report_input_snapshot(
            code,
            account_id=normalized_account_id,
            include_research=include_research,
            include_live_flows=include_live_flows,
            latest_trade_date=latest_trade_date,
            target_gate=target_gate,
        ),
        ttl_seconds=REPORT_INPUT_REDIS_TTL_SECONDS,
    )


def refresh_report_input_snapshot(
    ts_code: str,
    *,
    account_id: int | None = None,
    include_research: bool = True,
    include_live_flows: bool = False,
    latest_trade_date: date | None = None,
    target_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    code = _normalize_ts_code(ts_code)
    normalized_account_id = int(account_id or 0)
    trade_date = latest_trade_date or _latest_trade_date(code)
    anchor = _anchor_evidence(trade_date)
    trade_date = _plain_date(trade_date)
    inputs = stock_report_input_snapshot(
        code,
        include_research=include_research,
        include_live_flows=include_live_flows,
    )
    table_gate = _report_input_quality_gate(as_of=trade_date, include_live_flows=include_live_flows)
    target_gate = target_gate or _target_input_quality_gate(
        ts_code=code,
        as_of=trade_date,
        include_live_flows=include_live_flows,
        anchor=anchor,
    )
    target_version = _target_gate_version(target_gate)
    gate = _combine_input_quality_gates(table_gate=table_gate, target_gate=target_gate)
    summary = inputs.get("summary") if isinstance(inputs.get("summary"), dict) else {}
    data_quality = _merge_input_data_quality(inputs.get("data_quality") or {}, gate)
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "query_version": REPORT_INPUT_QUERY_VERSION,
        "snapshot_scope": REPORT_INPUT_SNAPSHOT_SCOPE,
        "status": gate["status"],
        "grade": gate["grade"],
        "target_gate": target_gate,
        "ts_code": code,
        "account_id": normalized_account_id if normalized_account_id > 0 else None,
        "latest_trade_date": trade_date.isoformat(),
        "include_research": bool(include_research),
        "include_live_flows": bool(include_live_flows),
        "summary": summary,
        "inputs": inputs.get("inputs") or {},
        "data_quality": data_quality,
    }
    _save_snapshot(result, account_id=normalized_account_id, latest_trade_date=trade_date)
    response = {
        **result,
        "query_mode": "report_input_live_snapshot",
        "snapshot": {
            "snapshot_hit": False,
            "scope": REPORT_INPUT_SNAPSHOT_SCOPE,
            "query_version": REPORT_INPUT_QUERY_VERSION,
            "ts_code": code,
            "account_id": normalized_account_id if normalized_account_id > 0 else None,
            "latest_trade_date": trade_date.isoformat(),
            "generated_at": result["generated_at"],
        },
    }
    set_json(
        _redis_key(
            ts_code=code,
            account_id=normalized_account_id,
            latest_trade_date=trade_date,
            include_research=include_research,
            include_live_flows=include_live_flows,
            target_version=target_version,
        ),
        response,
        ttl_seconds=REPORT_INPUT_REDIS_TTL_SECONDS,
    )
    return response


def _load_snapshot(
    *,
    ts_code: str,
    account_id: int,
    latest_trade_date: date,
    include_research: bool,
    include_live_flows: bool,
    target_version: str,
) -> dict[str, Any] | None:
    if not _snapshot_table_exists():
        return None
    row = fetch_one(
        """
        SELECT input_summary, snapshot, generated_at
        FROM report_input_snapshots
        WHERE snapshot_scope = :scope
          AND query_version = :query_version
          AND ts_code = :ts_code
          AND account_id = :account_id
          AND latest_trade_date = :latest_trade_date
          AND include_research = :include_research
          AND include_live_flows = :include_live_flows
        """,
        {
            "scope": REPORT_INPUT_SNAPSHOT_SCOPE,
            "query_version": REPORT_INPUT_QUERY_VERSION,
            "ts_code": ts_code,
            "account_id": int(account_id or 0),
            "latest_trade_date": latest_trade_date,
            "include_research": bool(include_research),
            "include_live_flows": bool(include_live_flows),
        },
    )
    if not row or not isinstance(row.get("snapshot"), dict):
        return None
    snapshot = dict(row["snapshot"])
    if _target_gate_version(snapshot.get("target_gate") or {}) != target_version:
        return None
    generated_at = row.get("generated_at")
    snapshot.update(
        {
            "query_mode": "report_input_snapshot",
            "snapshot": {
                "snapshot_hit": True,
                "scope": REPORT_INPUT_SNAPSHOT_SCOPE,
                "query_version": REPORT_INPUT_QUERY_VERSION,
                "ts_code": ts_code,
                "account_id": account_id if account_id > 0 else None,
                "latest_trade_date": latest_trade_date.isoformat(),
                "generated_at": _iso(generated_at),
            },
        }
    )
    return snapshot


def _save_snapshot(result: dict[str, Any], *, account_id: int, latest_trade_date: date) -> None:
    if not _snapshot_table_exists():
        return
    execute(
        """
        INSERT INTO report_input_snapshots (
            snapshot_scope, query_version, ts_code, account_id, latest_trade_date,
            include_research, include_live_flows, input_summary, snapshot, generated_at
        )
        VALUES (
            :scope, :query_version, :ts_code, :account_id, :latest_trade_date,
            :include_research, :include_live_flows, CAST(:input_summary AS jsonb),
            CAST(:snapshot AS jsonb), now()
        )
        ON CONFLICT (
            snapshot_scope, query_version, ts_code, account_id, latest_trade_date,
            include_research, include_live_flows
        )
        DO UPDATE SET
            input_summary = EXCLUDED.input_summary,
            snapshot = EXCLUDED.snapshot,
            generated_at = now()
        """,
        {
            "scope": REPORT_INPUT_SNAPSHOT_SCOPE,
            "query_version": REPORT_INPUT_QUERY_VERSION,
            "ts_code": result["ts_code"],
            "account_id": int(account_id or 0),
            "latest_trade_date": latest_trade_date,
            "include_research": bool(result.get("include_research")),
            "include_live_flows": bool(result.get("include_live_flows")),
            "input_summary": json.dumps(result.get("summary") or {}, ensure_ascii=False, default=str),
            "snapshot": json.dumps(result, ensure_ascii=False, default=str),
        },
    )


def _report_input_quality_gate(*, as_of: date, include_live_flows: bool) -> dict[str, Any]:
    datasets = ["daily", "daily_basic", "adj_factors", "factor_snapshots"]
    if include_live_flows:
        datasets.append("stock_fund_flow_daily")
    return assess_required_datasets(datasets, as_of=as_of)


def _target_input_quality_gate(
    *,
    ts_code: str,
    as_of: date,
    include_live_flows: bool,
    anchor: dict[str, Any] | None = None,
) -> dict[str, Any]:
    as_of = _plain_date(as_of)
    specs = [*_CORE_COVERAGE_DATASETS, ("factor_snapshots", "factor_snapshot_documents", "data_as_of")]
    if include_live_flows:
        specs.append(("stock_fund_flow_daily", "ts_stock_fund_flows", "trade_date"))
    # The three Timescale coverage reads stay on the exact, transactionally
    # maintained point summary. Factor coverage comes from the complete factor
    # document materialization (not an arbitrary long-format factor row). The
    # optional physical fund-flow arm is bounded to the report input's 45-day
    # historical window on both sides.
    query = """
        WITH requested(dataset, table_name, ord) AS (
            VALUES
                ('daily', 'ts_daily_quotes', 1),
                ('daily_basic', 'ts_daily_basic', 2),
                ('adj_factors', 'ts_adj_factors', 3)
        ), summary_evidence AS (
            SELECT requested.dataset, requested.table_name, requested.ord,
                   state.status, summary.latest
            FROM requested
            LEFT JOIN data_coverage_summary_state state
              ON state.table_name = requested.table_name
            LEFT JOIN data_coverage_summary summary
              ON summary.table_name = requested.table_name
             AND summary.ts_code = :ts_code
        ), summary_gate AS (
            SELECT COUNT(*) FILTER (WHERE status = 'READY') = COUNT(*)
               AND COUNT(*) FILTER (WHERE latest IS NOT NULL) = COUNT(*) AS trusted
            FROM summary_evidence
        )
        SELECT evidence.dataset,
               CASE WHEN gate.trusted THEN evidence.latest ELSE NULL END AS latest
        FROM summary_evidence evidence
        CROSS JOIN summary_gate gate
        UNION ALL
        SELECT 'factor_snapshots' AS dataset,
               (
                   SELECT CASE
                              WHEN jsonb_typeof(document) = 'object'
                               AND document ? 'composite_score'
                               AND document ? 'factors'
                               AND jsonb_typeof(document -> 'factors') = 'array'
                               AND CASE
                                       WHEN jsonb_typeof(document -> 'factors') = 'array'
                                       THEN jsonb_array_length(document -> 'factors') > 0
                                       ELSE FALSE
                                   END
                               AND jsonb_typeof(document -> 'summary') = 'object'
                               AND jsonb_typeof(document -> 'summary' -> 'missing') = 'array'
                              THEN data_as_of
                              ELSE NULL
                          END
                   FROM factor_snapshot_documents
                   WHERE ts_code = :ts_code
                     AND factor_date <= :as_of
                     AND data_as_of <= :as_of
                   ORDER BY factor_date DESC
                   LIMIT 1
               ) AS latest
    """
    if include_live_flows:
        query += """
            UNION ALL
            SELECT 'stock_fund_flow_daily' AS dataset,
                   (
                       SELECT trade_date
                       FROM ts_stock_fund_flows
                       WHERE ts_code = :ts_code
                         AND trade_date >= :flow_start
                         AND trade_date <= :flow_end
                       ORDER BY trade_date DESC
                       LIMIT 1
                   ) AS latest
        """
    query_failed = False
    try:
        rows = fetch_all(
            query,
            {
                "ts_code": ts_code,
                "as_of": as_of,
                "flow_start": as_of - timedelta(days=REPORT_INPUT_LIVE_FLOW_WINDOW_DAYS),
                "flow_end": as_of,
            },
        )
    except Exception:  # a target coverage read failure must fail closed without leaking internals
        rows = []
        query_failed = True
    latest_by_dataset = {
        str(row.get("dataset")): _date_value(row.get("latest"))
        for row in rows
    }
    anchor_evidence = dict(anchor or _trusted_explicit_anchor(as_of))
    anchor_trusted = anchor_evidence.get("trusted") is True
    anchor_reason = str(anchor_evidence.get("reason") or "market_anchor_untrusted")
    evidence: list[dict[str, Any]] = []
    reasons: list[str] = []
    for dataset, table_name, date_column in specs:
        latest = latest_by_dataset.get(dataset)
        if not anchor_trusted:
            status = "missing"
            reason = anchor_reason
        elif query_failed:
            status = "missing"
            reason = "target_coverage_query_failed"
        elif latest is None:
            status = "missing"
            reason = "target_latest_missing"
        elif latest < as_of:
            status = "stale"
            reason = f"target_lag_days={(as_of - latest).days}"
        else:
            status = "fresh"
            reason = None
        if reason:
            reasons.append(f"{dataset}:{reason}")
        evidence.append(
            {
                "dataset": dataset,
                "table": table_name,
                "date_column": date_column,
                "status": status,
                "latest_trade_date": latest.isoformat() if latest else None,
                "target_trade_date": as_of.isoformat(),
                "reason": reason,
            }
        )
    missing_count = sum(1 for row in evidence if row["status"] == "missing")
    stale_count = sum(1 for row in evidence if row["status"] == "stale")
    status = "missing" if missing_count else "stale" if stale_count else "fresh"
    return {
        "status": status,
        "grade": "DEGRADED" if status != "fresh" else "OK",
        "as_of": as_of.isoformat(),
        "anchor": anchor_evidence,
        "ts_code": ts_code,
        "datasets": evidence,
        "reasons": reasons,
        "stale_count": stale_count,
        "missing_count": missing_count,
    }


def _combine_input_quality_gates(*, table_gate: dict[str, Any], target_gate: dict[str, Any]) -> dict[str, Any]:
    rank = {"fresh": 0, "stale": 1, "missing": 2}
    table_status = str(table_gate.get("status") or "missing")
    target_status = str(target_gate.get("status") or "missing")
    status = max((table_status, target_status), key=lambda item: rank.get(item, 2))
    reasons = list(dict.fromkeys([*(table_gate.get("reasons") or []), *(target_gate.get("reasons") or [])]))
    return {
        **table_gate,
        "status": status,
        "grade": "DEGRADED" if status != "fresh" else "OK",
        "reasons": reasons,
        "stale_count": max(int(table_gate.get("stale_count") or 0), int(target_gate.get("stale_count") or 0)),
        "missing_count": max(int(table_gate.get("missing_count") or 0), int(target_gate.get("missing_count") or 0)),
        "table_gate": table_gate,
        "target_gate": target_gate,
    }


def _merge_input_data_quality(existing: Any, gate: dict[str, Any]) -> dict[str, Any]:
    base = dict(existing) if isinstance(existing, dict) else {}
    return {
        **base,
        "gate": gate,
        "table_gate": gate.get("table_gate"),
        "target_gate": gate.get("target_gate"),
        "status": gate.get("status"),
        "grade": gate.get("grade"),
        "reasons": gate.get("reasons") or [],
    }


def _latest_trade_date(_ts_code: str | None = None) -> date:
    """Return a usable market candidate date carrying trust evidence.

    The target symbol is deliberately irrelevant. Using its own latest row as
    the comparison anchor lets a uniformly stale symbol certify itself fresh.
    The daily-quotes OK registry date and the READY exact-summary market date
    must agree to be trusted. A partial/divergent state still supplies its market
    candidate for stable response/cache partitioning, but the attached evidence
    forces the target gate to missing. With no candidate, Shanghai's explicit
    current business date is used only as a comparison date, never as fresh proof.
    """
    query_failed = False
    try:
        row = fetch_one(
            """
            WITH registry_anchor AS (
                SELECT MAX(trade_date) AS latest
                FROM data_sync_progress
                WHERE status = 'OK'
                  AND dataset = 'daily'
            ), summary_anchor AS (
                SELECT MAX(summary.latest) AS latest
                FROM data_coverage_summary summary
                JOIN data_coverage_summary_state state
                  ON state.table_name = summary.table_name
                 AND state.status = 'READY'
                WHERE summary.table_name = 'ts_daily_quotes'
            )
            SELECT registry.latest AS registry_latest,
                   summary.latest AS summary_latest,
                   registry.latest IS NOT NULL
               AND summary.latest IS NOT NULL
               AND registry.latest = summary.latest AS trusted
            FROM registry_anchor registry
            CROSS JOIN summary_anchor summary
            """
        ) or {}
    except Exception:
        row = {}
        query_failed = True
    registry_latest = _date_value(row.get("registry_latest"))
    summary_latest = _date_value(row.get("summary_latest"))
    trusted = bool(
        row.get("trusted") is True
        and registry_latest is not None
        and summary_latest is not None
        and registry_latest == summary_latest
    )
    candidates = [value for value in (registry_latest, summary_latest) if value is not None]
    candidate = max(candidates) if candidates else _shanghai_today()
    if trusted:
        reason = None
    elif query_failed:
        reason = "market_anchor_query_failed"
    elif registry_latest is None and summary_latest is None:
        reason = "market_anchor_missing"
    elif registry_latest is None:
        reason = "market_anchor_registry_missing"
    elif summary_latest is None:
        reason = "market_anchor_summary_missing"
    else:
        reason = "market_anchor_mismatch"
    return _AnchoredDate(
        candidate,
        {
            "trusted": trusted,
            "registry_latest": registry_latest.isoformat() if registry_latest else None,
            "summary_latest": summary_latest.isoformat() if summary_latest else None,
            "candidate_date": candidate.isoformat(),
            "reason": reason,
        },
    )


def _anchor_evidence(value: date) -> dict[str, Any]:
    evidence = getattr(value, "anchor_evidence", None)
    return dict(evidence) if isinstance(evidence, dict) else _trusted_explicit_anchor(value)


def _plain_date(value: date) -> date:
    return date(value.year, value.month, value.day)


def _trusted_explicit_anchor(value: date) -> dict[str, Any]:
    rendered = value.isoformat()
    return {
        "trusted": True,
        "registry_latest": rendered,
        "summary_latest": rendered,
        "candidate_date": rendered,
        "reason": None,
    }


def _shanghai_today() -> date:
    return datetime.now(_SHANGHAI_TZ).date()


def _redis_key(
    *,
    ts_code: str,
    account_id: int,
    latest_trade_date: date,
    include_research: bool,
    include_live_flows: bool,
    target_version: str,
) -> str:
    return cache_key(
        "report_input_snapshot",
        REPORT_INPUT_SNAPSHOT_SCOPE,
        REPORT_INPUT_QUERY_VERSION,
        ts_code,
        f"account={int(account_id or 0)}",
        latest_trade_date.isoformat(),
        f"research={int(bool(include_research))}",
        f"liveflows={int(bool(include_live_flows))}",
        f"target={target_version}",
    )


def _snapshot_table_exists() -> bool:
    return _table_exists("report_input_snapshots")


def _table_exists(table_name: str) -> bool:
    try:
        return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))
    except Exception:
        return False


def _normalize_ts_code(value: str) -> str:
    return code_to_ts_code(value)  # ST-2 案 B:委托 shared(修盲 9→SH 误吞 920)


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else str(value) if value else None


def _date_value(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _target_gate_version(target_gate: dict[str, Any]) -> str:
    encoded = json.dumps(target_gate, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
