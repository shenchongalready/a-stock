"""risk_model_repository 拆分 · 估值面板/单元/日历（BulkEstimationPanelStore + load_estimation_panel_* + 交易日历 + claim units）（GOD-FILE-SPLIT-001 B1、纯移零逻辑改）。"""
from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

import numpy as np
from sqlalchemy import text

from src.config import risk_model_config as risk_cfg
from src.infrastructure.postgres import fetch_all, fetch_val, session_scope
from src.repositories import pit_data_repository
from src.quant.fundamental_ttm import FUNDAMENTAL_PERIOD_LIMIT
from src.utils.coercion import to_float
from src.repositories.risk_model_repository_parts.helpers import *  # noqa: F401,F403


_DAILY_INPUT_TABLES = ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors")


def risk_model_daily_input_snapshot(trade_date: date) -> dict[str, Any]:
    """Return a deterministic version of the target-day market inputs.

    The source hypertables predate ``updated_at``.  ``ingest_batch_id`` is the
    equivalent writer version, while the ordered content hash detects an
    in-place correction that reuses a batch id.
    """

    dependencies: dict[str, dict[str, Any]] = {}
    for table_name in _DAILY_INPUT_TABLES:
        row = fetch_all(
            f"""
            SELECT
                COUNT(*)::bigint AS row_count,
                MAX(ingest_batch_id) AS max_ingest_batch_id,
                md5(COALESCE(
                    string_agg(md5(to_jsonb(source_row)::text), '' ORDER BY source_row.ts_code),
                    ''
                )) AS content_hash
            FROM {table_name} AS source_row
            WHERE trade_date = :trade_date
            """,
            {"trade_date": trade_date},
        )
        evidence = row[0] if row else {}
        dependencies[table_name] = {
            "row_count": int(evidence.get("row_count") or 0),
            "max_ingest_batch_id": evidence.get("max_ingest_batch_id"),
            "content_hash": str(
                evidence.get("content_hash") or hashlib.md5(b"").hexdigest()
            ),
        }
    canonical = json.dumps(
        dependencies,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return {
        "trade_date": trade_date.isoformat(),
        "dependencies": dependencies,
        "fingerprint": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def risk_model_daily_output_counts(trade_date: date) -> dict[str, int]:
    """Read exact persisted output counts used by the daily success contract."""

    rows = fetch_all(
        """
        SELECT
            (SELECT COUNT(*) FROM factor_exposures WHERE trade_date = :trade_date) AS factor_exposures,
            (SELECT COUNT(DISTINCT ts_code) FROM factor_exposures WHERE trade_date = :trade_date)
                AS exposure_universe,
            (SELECT COUNT(*) FROM factor_returns WHERE trade_date = :trade_date) AS factor_returns,
            (SELECT COUNT(*) FROM factor_covariance WHERE trade_date = :trade_date) AS factor_covariance,
            (SELECT COUNT(*) FROM specific_returns WHERE trade_date = :trade_date) AS specific_returns,
            (SELECT COUNT(DISTINCT ts_code) FROM specific_returns WHERE trade_date = :trade_date)
                AS specific_return_universe,
            (SELECT COUNT(*) FROM specific_risk WHERE trade_date = :trade_date) AS specific_risk,
            (SELECT COUNT(DISTINCT ts_code) FROM specific_risk WHERE trade_date = :trade_date)
                AS specific_risk_universe
        """,
        {"trade_date": trade_date},
    )
    row = rows[0] if rows else {}
    return {
        key: int(row.get(key) or 0)
        for key in (
            "factor_exposures",
            "exposure_universe",
            "factor_returns",
            "factor_covariance",
            "specific_returns",
            "specific_return_universe",
            "specific_risk",
            "specific_risk_universe",
        )
    }


def _canonical_anchor_period(as_of: date, *row_sets: list[dict[str, Any]]) -> date | None:
    candidates = [
        period
        for rows in row_sets
        for row in rows
        for ann_date in [pit_data_repository.date_value(row.get("ann_date"))]
        for period in [pit_data_repository.date_value(row.get("end_date"))]
        if ann_date is not None and ann_date <= as_of and period is not None
    ]
    return max(candidates) if candidates else None


def _announced_row_for_period(
    rows: list[dict[str, Any]],
    as_of: date,
    period: date | None,
) -> dict[str, Any] | None:
    if period is None:
        return None
    for row in rows:
        ann_date = pit_data_repository.date_value(row.get("ann_date"))
        end_date = pit_data_repository.date_value(row.get("end_date"))
        if ann_date is not None and ann_date <= as_of and end_date == period:
            return row
    return None


def claim_risk_model_daily_units(
    *,
    group_key: str,
    target_dates: list[date],
    limit: int,
    task_run_id: int | None = None,
) -> list[dict[str, Any]]:
    if not target_dates:
        return []
    return fetch_all(
        """
        WITH picked AS (
            SELECT id
            FROM data_sync_units
            WHERE group_key = :group_key
              AND window_start = ANY(:target_dates)
              AND window_end = window_start
              AND status IN ('PENDING', 'FAILED', 'STALE')
              AND (status = 'STALE' OR attempt_count < max_attempts)
            ORDER BY window_start ASC, id ASC
            LIMIT :limit
            FOR UPDATE SKIP LOCKED
        )
        UPDATE data_sync_units u
        SET status = 'RUNNING',
            task_run_id = COALESCE(:task_run_id, task_run_id),
            attempt_count = attempt_count + 1,
            locked_at = now(),
            heartbeat_at = now(),
            started_at = COALESCE(started_at, now()),
            finished_at = NULL,
            error_code = NULL,
            error_summary = NULL,
            updated_at = now()
        FROM picked
        WHERE u.id = picked.id
        RETURNING u.*
        """,
        {
            "group_key": group_key,
            "target_dates": target_dates,
            "limit": max(int(limit), 1),
            "task_run_id": task_run_id,
        },
    )


class RiskModelOrphanUnitError(RuntimeError):
    """A target RUNNING unit cannot be safely reclaimed by this task attempt."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        unit_ids = [int(row["id"]) for row in rows]
        super().__init__(f"risk model target has unfenceable RUNNING units: {unit_ids}")


def reclaim_expired_risk_model_daily_orphans(
    *,
    group_key: str,
    target_dates: list[date],
    task_run_id: int,
    stale_minutes: int,
) -> list[dict[str, Any]]:
    """Atomically reclaim only expired RUNNING targets owned by this task.

    If any target has another owner, a missing lease timestamp, or a live
    heartbeat/lock, the whole statement is a no-op and a typed error is raised.
    The subsequent normal claim increments ``attempt_count`` exactly once.
    """

    if not target_dates:
        return []
    rows = fetch_all(
        """
        WITH targets AS MATERIALIZED (
            SELECT
                id,
                task_run_id AS owner_task_run_id,
                attempt_count,
                locked_at,
                heartbeat_at,
                task_run_id = :task_run_id AS same_task,
                locked_at IS NOT NULL
                    AND locked_at < now() - (:stale_minutes * INTERVAL '1 minute')
                    AS lock_expired,
                heartbeat_at IS NOT NULL
                    AND heartbeat_at < now() - (:stale_minutes * INTERVAL '1 minute')
                    AS heartbeat_expired
            FROM data_sync_units
            WHERE group_key = :group_key
              AND window_start = ANY(:target_dates)
              AND window_end = window_start
              AND status = 'RUNNING'
            FOR UPDATE
        ),
        blockers AS (
            SELECT id
            FROM targets
            WHERE NOT same_task OR NOT lock_expired OR NOT heartbeat_expired
        ),
        reclaimed AS (
            UPDATE data_sync_units AS unit
            SET status = 'STALE',
                locked_at = NULL,
                heartbeat_at = NULL,
                error_code = 'ORPHAN_AFTER_SIGNAL',
                error_summary = 'expired same-task target reclaimed after worker signal',
                metadata = COALESCE(unit.metadata, '{}'::jsonb) || jsonb_build_object(
                    'risk_model_orphan_reclaim',
                    jsonb_build_object(
                        'reason', 'orphan_after_signal',
                        'task_run_id', :task_run_id,
                        'attempt_before_reclaim', unit.attempt_count,
                        'reclaimed_at', now()
                    )
                ),
                updated_at = now()
            FROM targets
            WHERE unit.id = targets.id
              AND NOT EXISTS (SELECT 1 FROM blockers)
            RETURNING unit.id, unit.task_run_id AS owner_task_run_id,
                      unit.attempt_count, unit.locked_at, unit.heartbeat_at
        )
        SELECT
            'blocked' AS outcome,
            id,
            owner_task_run_id,
            attempt_count,
            locked_at,
            heartbeat_at,
            same_task,
            lock_expired,
            heartbeat_expired
        FROM targets
        WHERE EXISTS (SELECT 1 FROM blockers)
        UNION ALL
        SELECT
            'reclaimed' AS outcome,
            id,
            owner_task_run_id,
            attempt_count,
            locked_at,
            heartbeat_at,
            TRUE AS same_task,
            TRUE AS lock_expired,
            TRUE AS heartbeat_expired
        FROM reclaimed
        ORDER BY id
        """,
        {
            "group_key": group_key,
            "target_dates": sorted(set(target_dates)),
            "task_run_id": int(task_run_id),
            "stale_minutes": max(int(stale_minutes), 1),
        },
    )
    blocked = [row for row in rows if row.get("outcome") == "blocked"]
    if blocked:
        raise RiskModelOrphanUnitError(blocked)
    return [row for row in rows if row.get("outcome") == "reclaimed"]


def risk_model_daily_unit_status_counts(
    *,
    group_key: str,
    target_dates: list[date],
) -> dict[str, int]:
    counts = {
        "PENDING": 0,
        "RUNNING": 0,
        "STALE": 0,
        "OK": 0,
        "FAILED": 0,
        "SKIPPED": 0,
    }
    if not target_dates:
        return counts
    rows = fetch_all(
        """
        SELECT status, COUNT(*) AS count
        FROM data_sync_units
        WHERE group_key = :group_key
          AND window_start = ANY(:target_dates)
          AND window_end = window_start
        GROUP BY status
        """,
        {"group_key": group_key, "target_dates": target_dates},
    )
    for row in rows:
        counts[str(row["status"])] = int(row["count"] or 0)
    return counts


@dataclass
class BulkEstimationPanelStore:
    start_date: date
    end_date: date
    lookback_days: int
    quote_rows: list[dict[str, Any]]
    financial_indicator_rows: list[dict[str, Any]] = field(default_factory=list)
    income_rows: list[dict[str, Any]] = field(default_factory=list)
    balance_rows: list[dict[str, Any]] = field(default_factory=list)
    cashflow_rows: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._quote_by_date: dict[date, list[dict[str, Any]]] = {}
        self._quote_by_code: dict[str, list[dict[str, Any]]] = {}
        for row in self.quote_rows:
            code = str(row.get("ts_code") or "").upper()
            trade_date = pit_data_repository.date_value(row.get("trade_date"))
            if not code or trade_date is None:
                continue
            normalized = {**row, "ts_code": code, "trade_date": trade_date}
            self._quote_by_date.setdefault(trade_date, []).append(normalized)
            self._quote_by_code.setdefault(code, []).append(normalized)
        for rows in self._quote_by_date.values():
            rows.sort(key=lambda item: str(item.get("ts_code") or ""))
        for rows in self._quote_by_code.values():
            rows.sort(key=lambda item: item["trade_date"])
        self._quote_dates_by_code = {
            code: [row["trade_date"] for row in rows]
            for code, rows in self._quote_by_code.items()
        }
        self._quote_index = {
            (code, row["trade_date"]): index
            for code, rows in self._quote_by_code.items()
            for index, row in enumerate(rows)
        }
        self._financial_indicators = _financial_rows_by_code(self.financial_indicator_rows)
        self._income = _financial_rows_by_code(self.income_rows)
        self._balance = _financial_rows_by_code(self.balance_rows)
        self._cashflow = _financial_rows_by_code(self.cashflow_rows)

    def rows_for_as_of(self, as_of: date, *, include_return_histories: bool = True) -> list[dict[str, Any]]:
        if as_of < self.start_date or as_of > self.end_date:
            raise ValueError(f"as_of {as_of.isoformat()} outside bulk store window")
        rows = self._quote_by_date.get(as_of, [])
        ts_codes = [str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")]
        market_histories = self._return_histories(as_of, ts_codes)
        result: list[dict[str, Any]] = []
        for row in rows:
            code = str(row.get("ts_code") or "").upper()
            prev = self._previous_quote(code, as_of)
            item = dict(row)
            item["prev_trade_date"] = prev.get("trade_date") if prev else None
            item["prev_close"] = prev.get("close") if prev else None
            item["prev_adj_factor"] = prev.get("adj_factor") if prev else None
            item["avg_amount"] = self._average_amount(code, as_of)
            anchor_period = _canonical_anchor_period(
                as_of,
                self._financial_indicators.get(code, []),
                self._income.get(code, []),
                self._balance.get(code, []),
                self._cashflow.get(code, []),
            )
            latest_fi = _announced_row_for_period(self._financial_indicators.get(code, []), as_of, anchor_period)
            latest_inc = _announced_row_for_period(self._income.get(code, []), as_of, anchor_period)
            latest_bal = _announced_row_for_period(self._balance.get(code, []), as_of, anchor_period)
            latest_cf = _announced_row_for_period(self._cashflow.get(code, []), as_of, anchor_period)
            for source in (latest_fi, latest_inc, latest_bal, latest_cf):
                if source:
                    item.update(source)
            histories = market_histories.get(code, {})
            if include_return_histories:
                item.update(histories)
            else:
                item.update(_rolling_descriptors_from_histories(histories))
            item.update(self._financial_histories(code, as_of))
            result.append(item)
        return result

    def _previous_quote(self, code: str, as_of: date) -> dict[str, Any] | None:
        index = self._quote_index.get((code, as_of))
        if index is None or index <= 0:
            return None
        return self._quote_by_code.get(code, [])[index - 1]

    def _average_amount(self, code: str, as_of: date) -> float | None:
        lower = as_of - timedelta(days=20)
        values = [
            value
            for row in self._quote_by_code.get(code, [])
            if lower < row["trade_date"] <= as_of
            for value in [to_float(row.get("amount"))]
            if value is not None
        ]
        return sum(values) / len(values) if values else None

    def _return_histories(self, as_of: date, ts_codes: list[str]) -> dict[str, dict[str, Any]]:
        selected = set(ts_codes)
        lower = as_of - timedelta(days=self.lookback_days)
        per_code: dict[str, list[dict[str, Any]]] = {}
        market_inputs: dict[date, list[tuple[float, float]]] = {}
        for code, rows in self._quote_by_code.items():
            dates = self._quote_dates_by_code.get(code) or []
            lower_idx = bisect_right(dates, lower)
            upper_idx = bisect_right(dates, as_of)
            window = [
                row
                for row in rows[lower_idx:upper_idx]
                if (to_float(row.get("close")) or 0.0) > 0
                and (to_float(row.get("adj_factor")) or 0.0) > 0
            ]
            if not window:
                continue
            enriched: list[dict[str, Any]] = []
            previous_adj_close: float | None = None
            for row in window:
                adj_close = (to_float(row.get("close")) or 0.0) * (to_float(row.get("adj_factor")) or 0.0)
                ret = math.log(adj_close / previous_adj_close) if previous_adj_close and previous_adj_close > 0 else None
                previous_adj_close = adj_close
                enriched_row = {**row, "ret": ret}
                enriched.append(enriched_row)
                mcap = to_float(row.get("total_mv"))
                if ret is not None and mcap is not None and mcap > 0:
                    market_inputs.setdefault(row["trade_date"], []).append((ret, mcap))
            per_code[code] = enriched
        market_by_date = {
            trade_date: sum(ret * weight for ret, weight in values) / sum(weight for _, weight in values)
            for trade_date, values in market_inputs.items()
            if sum(weight for _, weight in values) > 0
        }
        histories: dict[str, dict[str, Any]] = {}
        for code in selected:
            return_history: list[float] = []
            market_return_history: list[float] = []
            excess_return_history: list[float] = []
            turnover_history: list[float] = []
            for row in per_code.get(code, []):
                market_ret = market_by_date.get(row["trade_date"])
                if market_ret is None:
                    continue
                ret = row.get("ret")
                turnover = to_float(row.get("turnover_rate"))
                if ret is not None:
                    return_history.append(float(ret))
                    market_return_history.append(float(market_ret))
                    excess_return_history.append(float(ret) - float(market_ret))
                if turnover is not None:
                    turnover_history.append(turnover)
            histories[code] = {
                "return_history": return_history,
                "market_return_history": market_return_history,
                "excess_return_history": excess_return_history,
                "turnover_history": turnover_history,
            }
        return histories

    def _financial_histories(self, code: str, as_of: date) -> dict[str, Any]:
        latest_income = _latest_announced_rows(
            self._income.get(code, []),
            as_of,
            limit=FUNDAMENTAL_PERIOD_LIMIT,
        )
        latest_cashflow = _latest_announced_rows(
            self._cashflow.get(code, []),
            as_of,
            limit=FUNDAMENTAL_PERIOD_LIMIT,
        )
        latest_indicators = _latest_announced_rows(
            self._financial_indicators.get(code, []),
            as_of,
            limit=FUNDAMENTAL_PERIOD_LIMIT,
        )
        latest_balance = _latest_announced_rows(
            self._balance.get(code, []),
            as_of,
            limit=FUNDAMENTAL_PERIOD_LIMIT,
        )
        return _canonical_ttm_descriptors(
            latest_income,
            latest_cashflow,
            latest_indicators,
            latest_balance,
        )


def load_estimation_panel_rows(as_of: date, *, include_histories: bool = False) -> list[dict[str, Any]]:
    """Load PIT raw rows for RM-1.

    Financial statement joins are gated by `ann_date <= as_of`; rows without
    announcement dates are deliberately ignored to avoid look-ahead leakage.
    """
    history_select = ",\n            hist.return_history,\n            hist.turnover_history" if include_histories else ""
    history_join = """
        LEFT JOIN LATERAL (
            SELECT
                ARRAY_AGG(series.ret ORDER BY series.trade_date) FILTER (WHERE series.ret IS NOT NULL) AS return_history,
                ARRAY_AGG(series.turnover_rate ORDER BY series.trade_date) FILTER (WHERE series.turnover_rate IS NOT NULL) AS turnover_history
            FROM (
                SELECT
                    h.trade_date,
                    CASE
                        WHEN h.close IS NOT NULL AND haf.adj_factor IS NOT NULL
                         AND hp.close IS NOT NULL AND hafp.adj_factor IS NOT NULL
                         AND h.close > 0 AND haf.adj_factor > 0
                         AND hp.close > 0 AND hafp.adj_factor > 0
                        THEN LN((h.close::double precision * haf.adj_factor::double precision) / (hp.close::double precision * hafp.adj_factor::double precision))
                    END AS ret,
                    hb.turnover_rate::double precision AS turnover_rate
                FROM ts_daily_quotes h
                LEFT JOIN ts_adj_factors haf
                  ON haf.ts_code = h.ts_code AND haf.trade_date = h.trade_date
                LEFT JOIN ts_daily_basic hb
                  ON hb.ts_code = h.ts_code AND hb.trade_date = h.trade_date
                LEFT JOIN LATERAL (
                    SELECT trade_date, close
                    FROM ts_daily_quotes hp
                    WHERE hp.ts_code = h.ts_code
                      AND hp.trade_date < h.trade_date
                    ORDER BY hp.trade_date DESC
                    LIMIT 1
                ) hp ON TRUE
                LEFT JOIN ts_adj_factors hafp
                  ON hafp.ts_code = h.ts_code AND hafp.trade_date = hp.trade_date
                WHERE h.ts_code = q.ts_code
                  AND h.trade_date <= q.trade_date
                  AND h.trade_date > q.trade_date - INTERVAL '800 days'
                ORDER BY h.trade_date
            ) series
        ) hist ON TRUE
    """ if include_histories else ""
    sql = f"""
        SELECT
            q.ts_code,
            CAST(:as_of AS date) AS as_of_date,
            m.name,
            m.status,
            m.list_date,
            q.trade_date,
            q.close::double precision AS close,
            q.pre_close::double precision AS pre_close,
            q.pct_chg::double precision AS pct_chg,
            q.amount::double precision AS amount,
            af.adj_factor::double precision AS adj_factor,
            qp.trade_date AS prev_trade_date,
            qp.close::double precision AS prev_close,
            afp.adj_factor::double precision AS prev_adj_factor,
            adv.avg_amount::double precision AS avg_amount,
            b.total_mv::double precision AS total_mv,
            b.circ_mv::double precision AS circ_mv,
            b.pb::double precision AS pb,
            b.pe_ttm::double precision AS pe_ttm,
            b.turnover_rate::double precision AS turnover_rate,
            fi.roe::double precision AS roe,
            fi.grossprofit_margin::double precision AS grossprofit_margin,
            fi.netprofit_margin::double precision AS netprofit_margin,
            fi.debt_to_assets::double precision AS debt_to_assets,
            fi.eps::double precision AS eps,
            fi.bps::double precision AS bps,
            fi.ocfps::double precision AS ocfps,
            inc.total_revenue::double precision AS total_revenue,
            inc.n_income_attr_p::double precision AS n_income_attr_p,
            bal.total_assets::double precision AS total_assets,
            bal.total_liab::double precision AS total_liab,
            bal.total_hldr_eqy_inc_min_int::double precision AS total_hldr_eqy_inc_min_int,
            cf.n_cashflow_act::double precision AS n_cashflow_act,
            cf.free_cashflow::double precision AS free_cashflow
            {history_select}
        FROM ts_daily_quotes q
        LEFT JOIN stock_metadata m ON m.ts_code = q.ts_code
        LEFT JOIN ts_adj_factors af
          ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
        LEFT JOIN ts_daily_basic b
          ON b.ts_code = q.ts_code AND b.trade_date = q.trade_date
        LEFT JOIN LATERAL (
            SELECT trade_date, close
            FROM ts_daily_quotes qp
            WHERE qp.ts_code = q.ts_code
              AND qp.trade_date < q.trade_date
            ORDER BY qp.trade_date DESC
            LIMIT 1
        ) qp ON TRUE
        LEFT JOIN ts_adj_factors afp
          ON afp.ts_code = q.ts_code AND afp.trade_date = qp.trade_date
        LEFT JOIN LATERAL (
            SELECT AVG(amount) AS avg_amount
            FROM ts_daily_quotes qa
            WHERE qa.ts_code = q.ts_code
              AND qa.trade_date <= q.trade_date
              AND qa.trade_date > q.trade_date - INTERVAL '20 days'
              AND qa.amount IS NOT NULL
        ) adv ON TRUE
        LEFT JOIN LATERAL (
            SELECT MAX(candidate.end_date) AS end_date
            FROM (
                SELECT end_date FROM financial_indicators
                WHERE ts_code = q.ts_code AND ann_date IS NOT NULL AND ann_date <= :as_of
                UNION ALL
                SELECT end_date FROM income_statements
                WHERE ts_code = q.ts_code AND ann_date IS NOT NULL AND ann_date <= :as_of
                UNION ALL
                SELECT end_date FROM balance_sheets
                WHERE ts_code = q.ts_code AND ann_date IS NOT NULL AND ann_date <= :as_of
                UNION ALL
                SELECT end_date FROM cashflow_statements
                WHERE ts_code = q.ts_code AND ann_date IS NOT NULL AND ann_date <= :as_of
            ) candidate
        ) anchor ON TRUE
        LEFT JOIN LATERAL (
            SELECT *
            FROM financial_indicators fi
            WHERE fi.ts_code = q.ts_code
              AND fi.ann_date IS NOT NULL
              AND fi.ann_date <= :as_of
              AND fi.end_date = anchor.end_date
            ORDER BY fi.ann_date DESC, COALESCE(fi.update_flag, '') DESC, COALESCE(fi.report_type, '') DESC
            LIMIT 1
        ) fi ON TRUE
        LEFT JOIN LATERAL (
            SELECT *
            FROM income_statements inc
            WHERE inc.ts_code = q.ts_code
              AND inc.ann_date IS NOT NULL
              AND inc.ann_date <= :as_of
              AND inc.end_date = anchor.end_date
            ORDER BY inc.ann_date DESC, COALESCE(inc.update_flag, '') DESC, COALESCE(inc.report_type, '') DESC
            LIMIT 1
        ) inc ON TRUE
        LEFT JOIN LATERAL (
            SELECT *
            FROM balance_sheets bal
            WHERE bal.ts_code = q.ts_code
              AND bal.ann_date IS NOT NULL
              AND bal.ann_date <= :as_of
              AND bal.end_date = anchor.end_date
            ORDER BY bal.ann_date DESC, COALESCE(bal.update_flag, '') DESC, COALESCE(bal.report_type, '') DESC
            LIMIT 1
        ) bal ON TRUE
        LEFT JOIN LATERAL (
            SELECT *
            FROM cashflow_statements cf
            WHERE cf.ts_code = q.ts_code
              AND cf.ann_date IS NOT NULL
              AND cf.ann_date <= :as_of
              AND cf.end_date = anchor.end_date
            ORDER BY cf.ann_date DESC, COALESCE(cf.update_flag, '') DESC, COALESCE(cf.report_type, '') DESC
            LIMIT 1
        ) cf ON TRUE
        {history_join}
        WHERE q.trade_date = :as_of
        ORDER BY q.ts_code
        """
    return fetch_all(sql, {"as_of": as_of})


def industries_as_of(ts_codes: list[str], as_of: date, *, level: int = 1) -> dict[str, dict[str, Any]]:
    return pit_data_repository.industries_as_of(ts_codes, as_of, level=level)


def benchmark_memberships_as_of(
    as_of: date,
    *,
    index_codes: tuple[str, ...] = DEFAULT_BENCHMARK_INDEXES,
) -> dict[str, list[dict[str, Any]]]:
    return {index_code: pit_data_repository.constituents_as_of(index_code, as_of) for index_code in index_codes}


def previous_trade_date(as_of: date) -> date | None:
    value = fetch_val(
        """
        SELECT MAX(cal_date)::date
        FROM trade_calendar
        WHERE exchange = 'SSE'
          AND CAST(is_open AS text) IN ('1', 't', 'true')
          AND cal_date < :as_of
        """,
        {"as_of": as_of},
    )
    if value is None:
        value = fetch_val(
            """
            SELECT MAX(trade_date)::date
            FROM ts_daily_quotes
            WHERE trade_date < :as_of
            """,
            {"as_of": as_of},
        )
    return pit_data_repository.date_value(value)


def open_trade_dates(*, start_date: date, end_date: date) -> list[date]:
    rows = fetch_all(
        """
        SELECT cal_date
        FROM trade_calendar
        WHERE exchange = 'SSE'
          AND CAST(is_open AS text) IN ('1', 't', 'true')
          AND cal_date BETWEEN :start_date AND :end_date
        ORDER BY cal_date
        """,
        {"start_date": start_date, "end_date": end_date},
    )
    if rows:
        return [row["cal_date"] for row in rows if isinstance(row.get("cal_date"), date)]
    fallback = fetch_all(
        """
        SELECT DISTINCT trade_date
        FROM ts_daily_quotes
        WHERE trade_date BETWEEN :start_date AND :end_date
        ORDER BY trade_date
        """,
        {"start_date": start_date, "end_date": end_date},
    )
    return [row["trade_date"] for row in fallback if isinstance(row.get("trade_date"), date)]


def load_estimation_panel_rows_with_batch_histories(as_of: date, *, lookback_days: int = RISK_MODEL_HISTORY_LOOKBACK_DAYS) -> list[dict[str, Any]]:
    rows = load_estimation_panel_rows(as_of, include_histories=False)
    ts_codes = [str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")]
    if not ts_codes:
        return rows
    market_histories = _load_return_histories(ts_codes, as_of, lookback_days=lookback_days)
    financial_histories = _load_financial_histories(ts_codes, as_of)
    enriched: list[dict[str, Any]] = []
    for row in rows:
        code = str(row.get("ts_code") or "").upper()
        enriched.append({**row, **market_histories.get(code, {}), **financial_histories.get(code, {})})
    return enriched


def load_estimation_panel_rows_with_chunked_descriptors(
    as_of: date,
    *,
    lookback_days: int = RISK_MODEL_HISTORY_LOOKBACK_DAYS,
    chunk_size: int = 250,
    progress_callback: Callable[[int, int], None] | None = None,
) -> list[dict[str, Any]]:
    """Load the one-day panel while bounding history-array residency.

    Return/turnover histories are read for one deterministic code chunk, reduced
    to the established rolling scalar descriptors, and released before the next
    chunk.  Cross-sectional standardization still runs once over the complete
    universe after these PIT-safe scalar inputs have been assembled.
    """

    rows = load_estimation_panel_rows(as_of, include_histories=False)
    by_code = {
        str(row.get("ts_code") or "").upper(): row
        for row in rows
        if row.get("ts_code")
    }
    codes = sorted(by_code)
    bounded_chunk = max(int(chunk_size), 1)
    enriched: list[dict[str, Any]] = []
    total = len(codes)
    for start in range(0, total, bounded_chunk):
        chunk_codes = codes[start : start + bounded_chunk]
        market_histories = _load_return_histories(
            chunk_codes,
            as_of,
            lookback_days=lookback_days,
        )
        financial_histories = _load_financial_histories(chunk_codes, as_of)
        for code in chunk_codes:
            histories = market_histories.get(code, {})
            enriched.append(
                {
                    **by_code[code],
                    **_rolling_descriptors_from_histories(histories),
                    **financial_histories.get(code, {}),
                }
            )
        if progress_callback is not None:
            progress_callback(min(start + len(chunk_codes), total), total)
    return enriched


def load_bulk_estimation_panel_store(
    *,
    start_date: date,
    end_date: date,
    lookback_days: int = RISK_MODEL_HISTORY_LOOKBACK_DAYS,
) -> BulkEstimationPanelStore:
    if end_date < start_date:
        raise ValueError("end_date must be >= start_date")
    preload_start = start_date - timedelta(days=max(int(lookback_days), 1))
    quote_rows = _load_bulk_quote_rows(preload_start=preload_start, end_date=end_date)
    ts_codes = sorted({str(row.get("ts_code") or "").upper() for row in quote_rows if row.get("ts_code")})
    return BulkEstimationPanelStore(
        start_date=start_date,
        end_date=end_date,
        lookback_days=max(int(lookback_days), 1),
        quote_rows=quote_rows,
        financial_indicator_rows=_load_bulk_financial_indicator_rows(ts_codes, end_date=end_date),
        income_rows=_load_bulk_income_rows(ts_codes, end_date=end_date),
        balance_rows=_load_bulk_balance_rows(ts_codes, end_date=end_date),
        cashflow_rows=_load_bulk_cashflow_rows(ts_codes, end_date=end_date),
    )
