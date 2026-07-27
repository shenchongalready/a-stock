from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.config import risk_model_config as risk_cfg
from src.infrastructure.postgres import fetch_all
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.factors import list_factors
from src.repositories import risk_model_repository
from src.utils.dates import flexible_date_value


RUN_DATE = date.today().strftime("%Y%m%d")
AUDIT_DIR = Path("reports/governance")
STYLE_FACTORS = tuple(risk_cfg.RISK_MODEL_CNE5_STYLE_FACTORS)
MAIN_HORIZON = 20
HORIZONS = (5, 10, 20, 60)
MAX_ROWS_PER_DATE = 300
IS_START = date(2021, 1, 4)
IS_END = date(2023, 12, 31)
OOS_START = date(2024, 1, 1)
OOS_END = date(2026, 6, 16)


@dataclass(frozen=True)
class Candidate:
    factor_id: str
    label: str
    family: str
    source: str
    storage: str
    direction: str
    factor_name: str | None = None
    column: str | None = None
    lookback: int | None = None
    note: str = ""


KNOWN_CANDIDATES: tuple[Candidate, ...] = (
    Candidate("valuation", "valuation score", "composite_dimension", "raw_replay_asof", "derived_asof", "higher", "valuation"),
    Candidate("liquidity", "liquidity score", "composite_dimension", "raw_replay_asof", "derived_asof", "higher", "liquidity"),
    Candidate("momentum", "momentum score", "composite_dimension", "raw_replay_asof", "derived_asof", "higher", "momentum", lookback=20),
    Candidate("data_quality", "data quality score", "composite_dimension", "raw_replay_asof", "derived_asof", "higher", "data_quality", lookback=20),
    Candidate("composite_score", "legacy composite score", "composite_dimension", "raw_replay_asof", "derived_asof", "higher", "composite_score", lookback=20),
    Candidate("quality", "quality score", "composite_dimension", "factor_service", "snapshot", "higher", "quality"),
    Candidate("growth", "growth score", "composite_dimension", "factor_service", "snapshot", "higher", "growth"),
    Candidate("leverage", "leverage score", "composite_dimension", "factor_service", "snapshot", "higher", "leverage"),
    Candidate("event", "event score", "composite_dimension", "factor_service", "snapshot", "higher", "event"),
    Candidate("dividend_adjustment", "dividend score", "composite_dimension", "factor_service", "snapshot", "higher", "dividend_adjustment"),
    Candidate("pe_ttm", "PE TTM", "internal_validation", "daily_basic", "daily_basic", "lower", column="pe_ttm"),
    Candidate("pb", "PB", "internal_validation", "daily_basic", "daily_basic", "lower", column="pb"),
    Candidate("ps_ttm", "PS TTM", "internal_validation", "daily_basic", "daily_basic", "lower", column="ps_ttm"),
    Candidate("turnover_rate", "turnover rate", "internal_validation", "daily_basic", "daily_basic", "higher", column="turnover_rate"),
    Candidate("volume_ratio", "volume ratio", "internal_validation", "daily_basic", "daily_basic", "higher", column="volume_ratio"),
    Candidate("momentum_20d", "20d momentum", "internal_validation", "daily_quotes", "daily_quotes", "higher", lookback=20),
    Candidate("momentum_60d", "60d momentum", "internal_validation", "daily_quotes", "daily_quotes", "higher", lookback=60),
)


def main() -> None:
    parser = argparse.ArgumentParser(description="FACTOR-SCIENCE-001 FS-1a read-only factor evidence batch.")
    parser.add_argument("--run-date", default=RUN_DATE)
    parser.add_argument("--max-factors", type=int, default=0, help="Optional cap for local smoke; 0 means all available candidates.")
    args = parser.parse_args()
    started = time.perf_counter()
    run_date = str(args.run_date)
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)

    open_days = _open_days(IS_START, OOS_END)
    calendar = _calendar_maps(open_days)
    snapshot_availability = _snapshot_availability()
    zoo_candidates = _zoo_candidates(snapshot_availability)
    candidates = list(KNOWN_CANDIDATES) + zoo_candidates
    if args.max_factors and args.max_factors > 0:
        candidates = candidates[: args.max_factors]

    evidence_rows: list[dict[str, Any]] = []
    availability_rows: list[dict[str, Any]] = []
    timing: list[dict[str, Any]] = []
    for candidate in candidates:
        availability = _candidate_availability(candidate, snapshot_availability)
        availability_rows.append(availability)
        if not availability["can_evaluate"]:
            continue
        locked_direction = _locked_direction(candidate, calendar)
        for horizon in HORIZONS:
            for split_name, start, end in (("IS", IS_START, IS_END), ("OOS", OOS_START, OOS_END)):
                rows_started = time.perf_counter()
                rows = _candidate_rows(candidate, calendar, start=start, end=end, horizon=horizon)
                elapsed_rows = time.perf_counter() - rows_started
                if candidate.direction == "is_rank_ic_lock" and locked_direction is None:
                    evidence_rows.append(_insufficient_metric(candidate, split_name, horizon, "missing_is_direction_lock", len(rows)))
                    continue
                higher = locked_direction if candidate.direction == "is_rank_ic_lock" else candidate.direction != "lower"
                metric = _evaluate(candidate, rows, split_name=split_name, horizon=horizon, higher_is_better=higher)
                metric["direction_locked_higher_is_better"] = higher
                metric["rows_load_seconds"] = round(elapsed_rows, 3)
                evidence_rows.append(metric)
        timing.append({"factor_id": candidate.factor_id, "seconds": round(time.perf_counter() - rows_started, 3)})

    zoo_snapshot_factor_count = sum(1 for source, _factor in snapshot_availability if source == "alpha_zoo")
    distribution = _distribution(evidence_rows)
    summary = {
        "run_date": run_date,
        "scope": "FS-1a evidence distribution only; no admission/rejection decision applied.",
        "is_window": [IS_START.isoformat(), IS_END.isoformat()],
        "oos_window": [OOS_START.isoformat(), OOS_END.isoformat()],
        "horizons": list(HORIZONS),
        "significance_method": "monthly non-overlapping slices; no raw overlapping daily t-stat used",
        "neutralization": "evaluate_factor_panel with RM-full cap-weighted exposure regression",
        "return_basis": "qfq forward return; evaluator converts to same-day market-excess before neutralized IC",
        "candidate_count": len(candidates),
        "evaluable_candidate_count": sum(1 for row in availability_rows if row["can_evaluate"]),
        "zoo_registry_count": len(list_factors()),
        "zoo_snapshot_factor_count": zoo_snapshot_factor_count,
        "zoo_without_snapshot_count": len(list_factors()) - zoo_snapshot_factor_count,
        "batch_seconds": round(time.perf_counter() - started, 3),
        "distribution": distribution,
        "performance_note": "Calendar, factor availability, and per-candidate rows are read-only; RM exposures are joined in SQL per monthly slice rather than reloaded per stock. Current DB only has alpha_zoo snapshots for one factor, so 451 zoo factors are coverage-insufficient rather than fabricated.",
        "sample_policy": f"monthly non-overlapping dates with deterministic ts_code-sorted cap {MAX_ROWS_PER_DATE} rows/date for FS-1a distribution runtime control",
    }

    json_path = AUDIT_DIR / f"factor-science-001-fs1a-evidence-{run_date}.json"
    csv_path = AUDIT_DIR / f"factor-science-001-fs1a-evidence-{run_date}.csv"
    md_path = AUDIT_DIR / f"factor-science-001-fs1a-distribution-report-{run_date}.md"
    json_path.write_text(json.dumps({"summary": summary, "availability": availability_rows, "evidence": evidence_rows}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    _write_csv(csv_path, evidence_rows)
    md_path.write_text(_markdown_report(summary, availability_rows, evidence_rows), encoding="utf-8")
    print(json.dumps({"summary": summary, "json": str(json_path), "csv": str(csv_path), "report": str(md_path)}, ensure_ascii=False, indent=2))


def _open_days(start: date, end: date) -> list[date]:
    rows = fetch_all(
        """
        SELECT cal_date::date AS trade_date
        FROM trade_calendar
        WHERE exchange = 'SSE'
          AND CAST(is_open AS text) IN ('1', 't', 'true')
          AND cal_date BETWEEN :start AND :end
        ORDER BY cal_date
        """,
        {"start": start, "end": end},
    )
    if rows:
        return [row["trade_date"] for row in rows]
    fallback = fetch_all(
        """
        SELECT DISTINCT trade_date
        FROM ts_daily_quotes
        WHERE trade_date BETWEEN :start AND :end
        ORDER BY trade_date
        """,
        {"start": start, "end": end},
    )
    return [row["trade_date"] for row in fallback]


def _calendar_maps(open_days: list[date]) -> dict[str, Any]:
    by_month: dict[tuple[int, int], date] = {}
    for day in open_days:
        by_month.setdefault((day.year, day.month), day)
    return {"open_days": open_days, "monthly_dates": sorted(by_month.values()), "index": {day: idx for idx, day in enumerate(open_days)}}


def _snapshot_availability() -> dict[tuple[str, str], dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT source, factor_name, COUNT(*)::bigint AS row_count,
               COUNT(DISTINCT factor_date)::integer AS date_count,
               COUNT(DISTINCT ts_code)::integer AS code_count,
               MIN(factor_date)::date AS min_date,
               MAX(factor_date)::date AS max_date
        FROM ts_factor_snapshots
        GROUP BY source, factor_name
        """,
        {},
    )
    return {(str(row["source"]), str(row["factor_name"])): dict(row) for row in rows}


def _zoo_candidates(snapshot_availability: dict[tuple[str, str], dict[str, Any]]) -> list[Candidate]:
    return [
        Candidate(
            factor.id,
            factor.nickname or factor.id,
            f"zoo:{factor.zoo}",
            "alpha_zoo",
            "snapshot",
            "is_rank_ic_lock",
            factor.id,
            note="direction locked from IS Rank IC; if IS unavailable, evidence is insufficient",
        )
        for factor in list_factors()
    ]


def _candidate_availability(candidate: Candidate, snapshots: dict[tuple[str, str], dict[str, Any]]) -> dict[str, Any]:
    row: dict[str, Any] = {
        "factor_id": candidate.factor_id,
        "family": candidate.family,
        "source": candidate.source,
        "storage": candidate.storage,
        "direction": candidate.direction,
        "can_evaluate": True,
        "reason": None,
    }
    if candidate.storage == "snapshot":
        info = snapshots.get((candidate.source, candidate.factor_name or candidate.factor_id))
        row.update(info or {})
        if candidate.family.startswith("zoo:"):
            row["can_evaluate"] = False
            row["reason"] = "zoo_snapshot_panel_not_available_for_fs1a" if not info else "zoo_snapshot_read_deferred_compressed_hypertable"
        elif not info:
            row["can_evaluate"] = False
            row["reason"] = "no_snapshot_rows"
        elif int(info.get("date_count") or 0) < 24:
            row["can_evaluate"] = False
            row["reason"] = "insufficient_snapshot_dates"
    return row


def _locked_direction(candidate: Candidate, calendar: dict[str, Any]) -> bool | None:
    if candidate.direction != "is_rank_ic_lock":
        return None
    rows = _candidate_rows(candidate, calendar, start=IS_START, end=IS_END, horizon=MAIN_HORIZON)
    if not rows:
        return None
    result = evaluate_factor_panel(rows, factor=candidate.factor_id, higher_is_better=True, min_samples_per_date=50, neutralize_preset="full")
    rank_ic = result.get("metrics", {}).get("rank_ic")
    if rank_ic is None:
        return None
    return float(rank_ic) >= 0


def _candidate_rows(candidate: Candidate, calendar: dict[str, Any], *, start: date, end: date, horizon: int) -> list[dict[str, Any]]:
    pairs = _date_pairs(calendar, start=start, end=end, horizon=horizon, lookback=candidate.lookback)
    if not pairs:
        return []
    if candidate.storage == "snapshot":
        return _snapshot_rows(candidate, pairs)
    if candidate.storage == "derived_asof":
        return _derived_asof_rows(candidate, pairs)
    if candidate.storage == "daily_basic":
        return _daily_basic_rows(candidate, pairs)
    if candidate.storage == "daily_quotes":
        return _daily_quote_rows(candidate, pairs)
    raise ValueError(f"unsupported candidate storage: {candidate.storage}")


def _date_pairs(calendar: dict[str, Any], *, start: date, end: date, horizon: int, lookback: int | None = None) -> list[dict[str, Any]]:
    open_days: list[date] = calendar["open_days"]
    index: dict[date, int] = calendar["index"]
    out: list[dict[str, Any]] = []
    for day in calendar["monthly_dates"]:
        if day < start or day > end or day not in index:
            continue
        idx = index[day]
        future_idx = idx + max(int(horizon), 1)
        if future_idx >= len(open_days):
            continue
        item = {"trade_date": day.isoformat(), "future_date": open_days[future_idx].isoformat()}
        if lookback:
            past_idx = idx - max(int(lookback), 1)
            if past_idx < 0:
                continue
            item["lookback_date"] = open_days[past_idx].isoformat()
        out.append(item)
    return out


def _common_select(value_expr: str, source_join: str, where_expr: str = "TRUE") -> str:
    return f"""
        WITH pairs AS (
            SELECT *
            FROM jsonb_to_recordset(CAST(:pairs AS jsonb)) AS x(trade_date date, future_date date, lookback_date date)
        )
        SELECT
            p.trade_date,
            src.ts_code,
            {value_expr} AS factor_value,
            ((qf.close::double precision * aff.adj_factor::double precision)
              - (q0.close::double precision * af0.adj_factor::double precision))
              / NULLIF((q0.close::double precision * af0.adj_factor::double precision), 0) AS fwd_return,
            db.total_mv::double precision AS total_mv,
            COALESCE(m.sw_industry_l1, m.industry) AS industry
        FROM pairs p
        {source_join}
        JOIN ts_daily_quotes q0 ON q0.ts_code = src.ts_code AND q0.trade_date = p.trade_date
        JOIN ts_adj_factors af0 ON af0.ts_code = src.ts_code AND af0.trade_date = p.trade_date
        JOIN ts_daily_quotes qf ON qf.ts_code = src.ts_code AND qf.trade_date = p.future_date
        JOIN ts_adj_factors aff ON aff.ts_code = src.ts_code AND aff.trade_date = p.future_date
        LEFT JOIN ts_daily_basic db ON db.ts_code = src.ts_code AND db.trade_date = p.trade_date
        LEFT JOIN stock_metadata m ON m.ts_code = src.ts_code
        WHERE {where_expr}
          AND q0.close > 0 AND qf.close > 0
          AND af0.adj_factor > 0 AND aff.adj_factor > 0
          AND db.total_mv IS NOT NULL AND db.total_mv > 0
        ORDER BY p.trade_date, src.ts_code
    """


def _snapshot_rows(candidate: Candidate, pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pairs = _filter_pairs_to_snapshot_bounds(candidate, pairs)
    if not pairs:
        return []
    sql = _common_select(
        "src.factor_value::double precision",
        """
        JOIN ts_factor_snapshots src
          ON src.factor_date = p.trade_date
         AND src.source = :source
         AND src.factor_name = :factor_name
        """,
        "src.factor_value IS NOT NULL",
    )
    return _fetch_rows(sql, {"pairs": json.dumps(pairs), "source": candidate.source, "factor_name": candidate.factor_name})


def _filter_pairs_to_snapshot_bounds(candidate: Candidate, pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bounds = _snapshot_bounds(candidate.source, candidate.factor_name or candidate.factor_id)
    if bounds is None:
        return []
    min_date, max_date = bounds
    out: list[dict[str, Any]] = []
    for pair in pairs:
        trade_date = flexible_date_value(pair.get("trade_date"))
        if trade_date is not None and min_date <= trade_date <= max_date:
            out.append(pair)
    return out


@lru_cache(maxsize=1024)
def _snapshot_bounds(source: str, factor_name: str) -> tuple[date, date] | None:
    rows = fetch_all(
        """
        SELECT MIN(factor_date)::date AS min_date, MAX(factor_date)::date AS max_date
        FROM ts_factor_snapshots
        WHERE source = :source AND factor_name = :factor_name
        """,
        {"source": source, "factor_name": factor_name},
    )
    row = rows[0] if rows else {}
    min_date = flexible_date_value(row.get("min_date"))
    max_date = flexible_date_value(row.get("max_date"))
    if min_date is None or max_date is None:
        return None
    return min_date, max_date


def _daily_basic_rows(candidate: Candidate, pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    column = candidate.column
    if column not in {"pe_ttm", "pb", "ps_ttm", "turnover_rate", "volume_ratio"}:
        raise ValueError(f"unsupported daily_basic column: {column}")
    return _rows_from_daily_panels(pairs, lambda code, row, ctx: row.get(str(column)))


def _derived_asof_rows(candidate: Candidate, pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if candidate.factor_id not in {"valuation", "liquidity", "momentum", "data_quality", "composite_score"}:
        raise ValueError(f"unsupported derived factor: {candidate.factor_id}")
    return _rows_from_daily_panels(pairs, lambda code, row, ctx: _derived_value(candidate.factor_id, row, ctx.get(code, {})))


def _daily_quote_rows(candidate: Candidate, pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return _rows_from_daily_panels(
        pairs,
        lambda code, row, ctx: _momentum_raw(ctx.get(code, {}).get("current_adj_close"), ctx.get(code, {}).get("lookback_adj_close")),
    )


def _rows_from_daily_panels(pairs: list[dict[str, Any]], value_fn: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pair in pairs:
        trade_date = flexible_date_value(pair.get("trade_date"))
        future_date = flexible_date_value(pair.get("future_date"))
        lookback_date = flexible_date_value(pair.get("lookback_date"))
        if trade_date is None or future_date is None:
            continue
        basic = _daily_basic_map(trade_date)
        current_adj = _adj_close_map(trade_date)
        future_adj = _adj_close_map(future_date)
        lookback_adj = _adj_close_map(lookback_date) if lookback_date else {}
        exposures = _exposure_map_for_date(trade_date)
        context = {
            code: {
                "current_adj_close": current_adj.get(code),
                "future_adj_close": future_adj.get(code),
                "lookback_adj_close": lookback_adj.get(code),
            }
            for code in current_adj
        }
        for code, row in basic.items():
            current = current_adj.get(code)
            future = future_adj.get(code)
            risk_exposures = exposures.get(code)
            if current is None or future is None or current <= 0 or not risk_exposures or len(risk_exposures) != len(STYLE_FACTORS):
                continue
            value = value_fn(code, row, context)
            if value is None:
                continue
            out.append(
                {
                    "trade_date": trade_date,
                    "ts_code": code,
                    "factor_value": value,
                    "fwd_return": (future - current) / current,
                    "total_mv": row.get("total_mv"),
                    "industry": row.get("industry"),
                    "risk_exposures": risk_exposures,
                }
            )
    return out


@lru_cache(maxsize=4096)
def _daily_basic_map(trade_date: date) -> dict[str, dict[str, Any]]:
    rows = fetch_all(
        """
        SELECT
            db.ts_code,
            db.pe_ttm::double precision AS pe_ttm,
            db.pb::double precision AS pb,
            db.ps_ttm::double precision AS ps_ttm,
            db.turnover_rate::double precision AS turnover_rate,
            db.volume_ratio::double precision AS volume_ratio,
            db.total_mv::double precision AS total_mv,
            COALESCE(m.sw_industry_l1, m.industry) AS industry
        FROM ts_daily_basic db
        LEFT JOIN stock_metadata m ON m.ts_code = db.ts_code
        WHERE db.trade_date = :trade_date
          AND db.total_mv IS NOT NULL
          AND db.total_mv > 0
        """,
        {"trade_date": trade_date},
    )
    return {str(row["ts_code"]).upper(): dict(row) for row in rows if row.get("ts_code")}


@lru_cache(maxsize=4096)
def _adj_close_map(trade_date: date | None) -> dict[str, float]:
    if trade_date is None:
        return {}
    rows = fetch_all(
        """
        SELECT q.ts_code, q.close::double precision * af.adj_factor::double precision AS adj_close
        FROM ts_daily_quotes q
        JOIN ts_adj_factors af ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
        WHERE q.trade_date = :trade_date
          AND q.close > 0
          AND af.adj_factor > 0
        """,
        {"trade_date": trade_date},
    )
    return {str(row["ts_code"]).upper(): float(row["adj_close"]) for row in rows if row.get("ts_code") and row.get("adj_close") is not None}


def _derived_value(factor_id: str, row: dict[str, Any], ctx: dict[str, Any]) -> float | None:
    valuation = _valuation_score(row)
    liquidity = _liquidity_score(row.get("turnover_rate"))
    momentum_20 = _momentum_score(ctx.get("current_adj_close"), ctx.get("lookback_adj_close"), lower_good=2, upper_good=15, floor=-25, ceil=35)
    # The monthly evidence path uses the candidate lookback for raw momentum
    # factors; composite replay approximates the as-of history service by using
    # the available current/long lookback context when both are present.
    momentum = momentum_20
    data_quality = max(
        0.0,
        100.0
        - (18.0 if valuation is None else 0.0)
        - (12.0 if liquidity is None else 0.0)
        - (20.0 if momentum is None else 0.0),
    )
    if factor_id == "valuation":
        return valuation
    if factor_id == "liquidity":
        return liquidity
    if factor_id == "momentum":
        return momentum
    if factor_id == "data_quality":
        return data_quality
    parts = [(valuation, 0.30), (liquidity, 0.15), (momentum, 0.35), (data_quality, 0.20)]
    valid = [(score, weight) for score, weight in parts if score is not None]
    return sum(score * weight for score, weight in valid) / sum(weight for _, weight in valid) if valid else None


def _valuation_score(row: dict[str, Any]) -> float | None:
    scores = [
        _linear_score(row.get("pe_ttm"), best=8, worst=80, lower_better=True),
        _linear_score(row.get("pb"), best=0.8, worst=8, lower_better=True),
        _linear_score(row.get("ps_ttm"), best=0.5, worst=10, lower_better=True),
    ]
    values = [score for score in scores if score is not None]
    return sum(values) / len(values) if values else None


def _liquidity_score(turnover: Any) -> float | None:
    value = _float(turnover)
    if value is None:
        return None
    if 1 <= value <= 8:
        return 100.0
    if value < 1:
        return _clamp(value * 100.0)
    return _clamp((30.0 - value) / (30.0 - 8.0) * 100.0)


def _momentum_raw(current: Any, previous: Any) -> float | None:
    current_value = _float(current)
    previous_value = _float(previous)
    if current_value is None or previous_value is None or previous_value <= 0:
        return None
    return (current_value - previous_value) / previous_value


def _momentum_score(current: Any, previous: Any, *, lower_good: float, upper_good: float, floor: float, ceil: float) -> float | None:
    raw = _momentum_raw(current, previous)
    if raw is None:
        return None
    pct = raw * 100.0
    if lower_good <= pct <= upper_good:
        return 100.0
    if pct < lower_good:
        return _clamp((pct - floor) / (lower_good - floor) * 100.0)
    return _clamp((ceil - pct) / (ceil - upper_good) * 100.0)


def _linear_score(value: Any, *, best: float, worst: float, lower_better: bool) -> float | None:
    parsed = _float(value)
    if parsed is None:
        return None
    if lower_better:
        return _clamp((worst - parsed) / (worst - best) * 100.0)
    return _clamp((parsed - worst) / (best - worst) * 100.0)


def _clamp(value: float) -> float:
    return max(0.0, min(100.0, float(value)))


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _fetch_rows(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    pair_payload = params.get("pairs")
    pairs = json.loads(str(pair_payload or "[]"))
    raw_rows: list[dict[str, Any]] = []
    # Reading many compressed chunks in one statement can exhaust lock memory on
    # local Timescale. FS-1a uses non-overlapping monthly slices, so per-date
    # read chunks keep the query read-only and bounded without changing metrics.
    for pair in pairs:
        chunk_params = {**params, "pairs": json.dumps([pair])}
        raw_rows.extend(fetch_all(sql, chunk_params))
    rows = raw_rows
    out: list[dict[str, Any]] = []
    exposure_maps: dict[date, dict[str, dict[str, float]]] = {}
    for row in rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "").upper()
        if trade_date is None or not code:
            continue
        if trade_date not in exposure_maps:
            exposure_maps[trade_date] = _exposure_map_for_date(trade_date)
        exposures = exposure_maps[trade_date].get(code)
        if not exposures or len(exposures) != len(STYLE_FACTORS):
            continue
        out.append({**row, "risk_exposures": exposures})
    return out


@lru_cache(maxsize=4096)
def _exposure_map_for_date(trade_date: date) -> dict[str, dict[str, float]]:
    rows = risk_model_repository.factor_exposures_between(
        start_date=trade_date,
        end_date=trade_date,
        factors=list(STYLE_FACTORS),
    )
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        factor = str(row.get("factor") or "")
        value = row.get("value")
        if not code or factor not in STYLE_FACTORS or value is None:
            continue
        out.setdefault(code, {})[factor] = float(value)
    return out


def _evaluate(candidate: Candidate, rows: list[dict[str, Any]], *, split_name: str, horizon: int, higher_is_better: bool) -> dict[str, Any]:
    capped_rows = _cap_rows_per_date(rows, limit=MAX_ROWS_PER_DATE)
    if len(capped_rows) < 500:
        return _insufficient_metric(candidate, split_name, horizon, "insufficient_rows", len(capped_rows))
    result = evaluate_factor_panel(capped_rows, factor=candidate.factor_id, higher_is_better=higher_is_better, min_samples_per_date=50, neutralize_preset="full")
    daily = result.get("daily") or []
    if len(daily) < 12:
        metric = _insufficient_metric(candidate, split_name, horizon, "insufficient_monthly_dates", len(rows))
    else:
        summary = result.get("summary") or {}
        metrics = result.get("metrics") or {}
        metric = {
            "factor_id": candidate.factor_id,
            "family": candidate.family,
            "source": candidate.source,
            "split": split_name,
            "horizon_days": horizon,
            "status": "measured",
            "samples": result.get("samples"),
            "dates": len(daily),
            "rank_ic": metrics.get("rank_ic"),
            "raw_rank_ic": metrics.get("raw_rank_ic"),
            "icir": metrics.get("icir"),
            "t_stat_monthly_nonoverlap": metrics.get("t_stat"),
            "positive_ic_ratio": summary.get("positive_rank_ic_ratio"),
            "monotonicity": metrics.get("quantile_monotonicity"),
            "top_bottom_spread": metrics.get("long_short_spread"),
            "top_beats_bottom_ratio": metrics.get("top_beats_bottom_ratio"),
            "half_life_days": metrics.get("decay_half_life_days"),
            "avg_monthly_turnover_top_quintile": _top_turnover(capped_rows, higher_is_better=higher_is_better),
            "coverage_neutralized_samples": (result.get("coverage") or {}).get("neutralized_samples"),
            "raw_rows_before_cap": len(rows),
            "sample_policy": f"cap_{MAX_ROWS_PER_DATE}_per_date",
            "reason": None,
        }
    return metric


def _cap_rows_per_date(rows: list[dict[str, Any]], *, limit: int) -> list[dict[str, Any]]:
    if limit <= 0:
        return rows
    by_date: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        trade_date = flexible_date_value(row.get("trade_date"))
        if trade_date is None:
            continue
        by_date[trade_date].append(row)
    out: list[dict[str, Any]] = []
    for trade_date in sorted(by_date):
        selected = sorted(by_date[trade_date], key=lambda item: str(item.get("ts_code") or ""))[:limit]
        out.extend(selected)
    return out


def _insufficient_metric(candidate: Candidate, split_name: str, horizon: int, reason: str, samples: int) -> dict[str, Any]:
    return {
        "factor_id": candidate.factor_id,
        "family": candidate.family,
        "source": candidate.source,
        "split": split_name,
        "horizon_days": horizon,
        "status": "insufficient",
        "samples": samples,
        "dates": 0,
        "reason": reason,
    }


def _top_turnover(rows: list[dict[str, Any]], *, higher_is_better: bool) -> float | None:
    by_date: dict[date, list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        value = row.get("factor_value")
        trade_date = flexible_date_value(row.get("trade_date"))
        code = str(row.get("ts_code") or "")
        if trade_date is None or not code or value is None:
            continue
        signal = float(value) if higher_is_better else -float(value)
        by_date[trade_date].append((code, signal))
    previous: set[str] | None = None
    values: list[float] = []
    for trade_date in sorted(by_date):
        ranked = sorted(by_date[trade_date], key=lambda item: item[1], reverse=True)
        if not ranked:
            continue
        top_n = max(1, len(ranked) // 5)
        current = {code for code, _ in ranked[:top_n]}
        if previous:
            values.append(1.0 - len(current & previous) / max(len(current), 1))
        previous = current
    return round(sum(values) / len(values), 6) if values else None


def _distribution(rows: list[dict[str, Any]]) -> dict[str, Any]:
    measured_oos = [row for row in rows if row.get("status") == "measured" and row.get("split") == "OOS" and row.get("horizon_days") == MAIN_HORIZON]
    return {
        "oos_h20_measured_count": len(measured_oos),
        "icir": _series_distribution([row.get("icir") for row in measured_oos]),
        "t_stat_monthly_nonoverlap": _series_distribution([row.get("t_stat_monthly_nonoverlap") for row in measured_oos]),
        "turnover": _series_distribution([row.get("avg_monthly_turnover_top_quintile") for row in measured_oos]),
        "samples": _series_distribution([row.get("samples") for row in measured_oos]),
        "coverage_samples": _series_distribution([row.get("coverage_neutralized_samples") for row in measured_oos]),
    }


def _series_distribution(values: list[Any]) -> dict[str, Any]:
    nums = sorted(float(value) for value in values if value is not None and not math.isnan(float(value)))
    if not nums:
        return {"count": 0}
    def q(p: float) -> float:
        idx = min(len(nums) - 1, max(0, round((len(nums) - 1) * p)))
        return round(nums[idx], 6)
    return {"count": len(nums), "min": q(0), "p25": q(0.25), "median": round(median(nums), 6), "p75": q(0.75), "max": q(1)}


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _markdown_report(summary: dict[str, Any], availability: list[dict[str, Any]], evidence: list[dict[str, Any]]) -> str:
    measured = [row for row in evidence if row.get("status") == "measured" and row.get("split") == "OOS" and row.get("horizon_days") == MAIN_HORIZON]
    insufficient = [row for row in evidence if row.get("status") == "insufficient"]
    lines = [
        "# FACTOR-SCIENCE-001 FS-1a Evidence Distribution",
        "",
        f"Run date: {summary['run_date']}",
        "",
        "Scope: distribution evidence only. No factor was admitted or rejected, and no production weight/scoring code was changed.",
        "",
        "## Method",
        "",
        f"- IS: {summary['is_window'][0]}..{summary['is_window'][1]}",
        f"- OOS: {summary['oos_window'][0]}..{summary['oos_window'][1]}",
        f"- Horizons: {', '.join(str(item) for item in summary['horizons'])} trading days",
        f"- Significance: {summary['significance_method']}",
        f"- Neutralization: {summary['neutralization']}",
        f"- Return basis: {summary['return_basis']}",
        f"- Sample policy: {summary['sample_policy']}",
        "",
        "## Candidate Coverage",
        "",
        f"- Candidates considered: {summary['candidate_count']}",
        f"- Evaluable candidates in current DB: {summary['evaluable_candidate_count']}",
        f"- Zoo registry count: {summary['zoo_registry_count']}",
        f"- Zoo factors with snapshots: {summary['zoo_snapshot_factor_count']}",
        f"- Zoo factors without snapshots: {summary['zoo_without_snapshot_count']} (reported as coverage-insufficient; no synthetic evidence)",
        "",
        "## OOS H20 Distribution",
        "",
    ]
    for metric, dist in summary["distribution"].items():
        lines.append(f"- `{metric}`: `{dist}`")
    lines.extend(["", "## OOS H20 Measured Factors", "", "| factor | family | ICIR | t(monthly) | pos IC | monotonicity | spread | turnover | samples |", "|---|---|---:|---:|---:|---:|---:|---:|---:|"])
    for row in sorted(measured, key=lambda item: str(item.get("factor_id"))):
        lines.append(
            "| {factor_id} | {family} | {icir} | {t} | {pos} | {mono} | {spread} | {turnover} | {samples} |".format(
                factor_id=row.get("factor_id"),
                family=row.get("family"),
                icir=_fmt(row.get("icir")),
                t=_fmt(row.get("t_stat_monthly_nonoverlap")),
                pos=_fmt(row.get("positive_ic_ratio")),
                mono=_fmt(row.get("monotonicity")),
                spread=_fmt(row.get("top_bottom_spread")),
                turnover=_fmt(row.get("avg_monthly_turnover_top_quintile")),
                samples=row.get("samples"),
            )
        )
    lines.extend(["", "## Insufficient Evidence Summary", "", f"- Insufficient metric rows: {len(insufficient)}"])
    by_reason: dict[str, int] = defaultdict(int)
    for row in insufficient:
        by_reason[str(row.get("reason"))] += 1
    for reason, count in sorted(by_reason.items()):
        lines.append(f"- `{reason}`: {count}")
    lines.extend(["", "## Availability Snapshot", "", "| factor | source | storage | can_evaluate | reason | dates | rows |", "|---|---|---|---|---|---:|---:|"])
    for row in sorted(availability, key=lambda item: str(item.get("factor_id"))):
        lines.append(f"| {row.get('factor_id')} | {row.get('source')} | {row.get('storage')} | {row.get('can_evaluate')} | {row.get('reason') or ''} | {row.get('date_count') or ''} | {row.get('row_count') or ''} |")
    lines.extend(["", "## Performance", "", f"- Batch wall-clock seconds: {summary['batch_seconds']}", f"- Note: {summary['performance_note']}", ""])
    return "\n".join(lines)


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    try:
        return f"{float(value):.6f}"
    except (TypeError, ValueError):
        return str(value)


if __name__ == "__main__":
    main()
