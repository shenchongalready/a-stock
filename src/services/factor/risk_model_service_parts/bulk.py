"""risk_model_service 拆分 · bulk(批装:preload/assemble_bulk + Risk 批上下文)。GOD-FILE-SPLIT-001 B2 纯移零逻辑改。"""
from __future__ import annotations

import multiprocessing
import time
from bisect import bisect_left, bisect_right, insort
from datetime import date, timedelta
from typing import Any, Callable

import numpy as np

from src.infrastructure.postgres import dispose_engine
from src.quant.factor_evaluation import evaluate_factor_panel
from src.quant.risk_model.exposures import STYLE_FACTORS, build_style_exposures
from src.quant.risk_model.panel import assemble_estimation_panel_from_rows
from src.quant.risk_model.regression import align_lagged_exposure_returns, cross_section_factor_returns
from src.quant.risk_model.risk import factor_covariance, specific_risk
from src.quant.risk_model.validation import style_exposure_orthogonality_report
from src.repositories import pit_data_repository, risk_model_repository
from src.services.data_sync.data_sync_unit_service import (
    heartbeat_units,
    mark_unit_failed,
    mark_unit_ok,
    prepare_sync_units,
    unit_status_counts,
)
from src.services.factor.risk_model_vra_service import apply_vra_to_factor_covariance_result


RISK_MODEL_DAILY_GROUP = "risk-model:daily"
RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS = 420
RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS = 140


def preload_bulk_estimation_panel_store(
    *,
    start_date: date | str,
    end_date: date | str,
) -> risk_model_repository.BulkEstimationPanelStore:
    start = _date_or_raise(start_date, "start_date")
    end = _date_or_raise(end_date, "end_date")
    return risk_model_repository.load_bulk_estimation_panel_store(start_date=start, end_date=end)



def assemble_bulk_estimation_panel(
    store: risk_model_repository.BulkEstimationPanelStore,
    as_of: date | str,
    *,
    benchmark_index_codes: tuple[str, ...] = risk_model_repository.DEFAULT_BENCHMARK_INDEXES,
    industry_level: int = 1,
    include_return_histories: bool = True,
) -> dict[str, Any]:
    as_of_date = _date_or_raise(as_of, "as_of")
    rows = store.rows_for_as_of(as_of_date, include_return_histories=include_return_histories)
    ts_codes = [str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")]
    industries = risk_model_repository.industries_as_of(ts_codes, as_of_date, level=industry_level)
    benchmarks = risk_model_repository.benchmark_memberships_as_of(as_of_date, index_codes=benchmark_index_codes)
    return assemble_estimation_panel_from_rows(
        rows,
        as_of=as_of_date,
        industries=industries,
        benchmark_memberships=benchmarks,
    )



def assemble_bulk_style_exposures(store: risk_model_repository.BulkEstimationPanelStore, as_of: date | str) -> dict[str, Any]:
    return build_style_exposures(assemble_bulk_estimation_panel(store, as_of, include_return_histories=False))


def assemble_daily_style_exposures_chunked(
    as_of: date | str,
    *,
    chunk_size: int,
    progress_callback: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Assemble one complete cross-section with bounded history-array chunks."""

    as_of_date = _date_or_raise(as_of, "as_of")
    rows = risk_model_repository.load_estimation_panel_rows_with_chunked_descriptors(
        as_of_date,
        chunk_size=max(int(chunk_size), 1),
        progress_callback=progress_callback,
    )
    ts_codes = [str(row.get("ts_code") or "").upper() for row in rows if row.get("ts_code")]
    industries = risk_model_repository.industries_as_of(ts_codes, as_of_date, level=1)
    benchmarks = risk_model_repository.benchmark_memberships_as_of(
        as_of_date,
        index_codes=risk_model_repository.DEFAULT_BENCHMARK_INDEXES,
    )
    panel = assemble_estimation_panel_from_rows(
        rows,
        as_of=as_of_date,
        industries=industries,
        benchmark_memberships=benchmarks,
    )
    return build_style_exposures(panel)



class _RiskHistoryCache:
    def __init__(self) -> None:
        self._factor_rows: dict[tuple[date, str], dict[str, Any]] = {}
        self._specific_rows: dict[tuple[date, str], dict[str, Any]] = {}

    @classmethod
    def seed(cls, first_date: date) -> "_RiskHistoryCache":
        cache = cls()
        factor_seed_as_of = first_date - timedelta(days=1)
        cache.update_factor_rows(
            risk_model_repository.factor_returns_history(
                factor_seed_as_of,
                lookback_days=RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS,
            )
        )
        for row in _specific_return_history(first_date):
            trade_date = pit_data_repository.date_value(row.get("trade_date"))
            code = str(row.get("ts_code") or "").upper()
            if trade_date is None or not code:
                continue
            cache._specific_rows[(trade_date, code)] = dict(row)
        return cache

    def update_factor_rows(self, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            trade_date = pit_data_repository.date_value(row.get("trade_date"))
            factor = str(row.get("factor") or "")
            if trade_date is None or not factor:
                continue
            self._factor_rows[(trade_date, factor)] = {
                "trade_date": trade_date,
                "factor": factor,
                "ret": row.get("ret"),
            }

    def update_specific_rows(self, trade_date: date, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            code = str(row.get("ts_code") or "").upper()
            if not code:
                continue
            self._specific_rows[(trade_date, code)] = {
                **row,
                "trade_date": trade_date.isoformat(),
                "ts_code": code,
            }

    def factor_history(self, as_of: date) -> list[dict[str, Any]]:
        lower_bound = as_of - timedelta(days=RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS)
        rows = [
            row
            for (trade_date, _), row in self._factor_rows.items()
            if lower_bound < trade_date <= as_of
        ]
        return sorted(rows, key=lambda row: (row["trade_date"], row["factor"]))

    def specific_history(self, as_of: date) -> list[dict[str, Any]]:
        lower_bound = as_of - timedelta(days=RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS)
        rows = [
            row
            for (trade_date, _), row in self._specific_rows.items()
            if lower_bound < trade_date < as_of
        ]
        return sorted(rows, key=lambda row: (row["trade_date"], row["ts_code"]))



class _BulkRiskBatchContext:
    def __init__(
        self,
        *,
        start_date: date,
        end_date: date,
        factor_rows: list[dict[str, Any]],
        exposure_rows: list[dict[str, Any]],
        exposure_context_rows: list[dict[str, Any]],
        return_panels: dict[date, dict[str, Any]],
        trade_dates: list[date],
        specific_rows: list[dict[str, Any]] | None = None,
    ) -> None:
        self.start_date = start_date
        self.end_date = end_date
        self._factor_rows_by_date: dict[date, dict[str, dict[str, Any]]] = {}
        self._factor_dates: list[date] = []
        self._specific_rows_by_date: dict[date, dict[str, dict[str, Any]]] = {}
        self._specific_dates: list[date] = []
        self._exposure_rows_by_date: dict[date, list[dict[str, Any]]] = {}
        self._context_by_date_code: dict[tuple[date, str], dict[str, Any]] = {}
        self._exposure_panel_cache: dict[date, dict[str, Any] | None] = {}
        self._return_panels = return_panels
        self._previous_trade_date = {
            trade_date: trade_dates[index - 1]
            for index, trade_date in enumerate(trade_dates)
            if index > 0
        }
        self.update_factor_rows(factor_rows)
        for row in exposure_rows:
            trade_date = pit_data_repository.date_value(row.get("trade_date"))
            code = str(row.get("ts_code") or "").upper()
            if trade_date is None or not code:
                continue
            self._exposure_rows_by_date.setdefault(trade_date, []).append({**row, "trade_date": trade_date, "ts_code": code})
        for row in exposure_context_rows:
            trade_date = pit_data_repository.date_value(row.get("trade_date"))
            code = str(row.get("ts_code") or "").upper()
            if trade_date is None or not code:
                continue
            self._context_by_date_code[(trade_date, code)] = row
        self._seed_specific_rows(specific_rows)

    @classmethod
    def load(cls, start_date: date, end_date: date) -> "_BulkRiskBatchContext":
        factor_seed_start = start_date - timedelta(days=RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS)
        specific_seed_start = start_date - timedelta(days=RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS)
        exposure_start = specific_seed_start - timedelta(days=30)
        factor_rows = risk_model_repository.factor_returns_between(
            start_date=min(factor_seed_start, specific_seed_start),
            end_date=end_date,
        )
        specific_rows = risk_model_repository.specific_returns_between(
            start_date=specific_seed_start + timedelta(days=1),
            end_date=start_date - timedelta(days=1),
        )
        exposure_rows = risk_model_repository.factor_exposures_between(start_date=exposure_start, end_date=end_date)
        exposure_context_rows = risk_model_repository.load_exposure_panel_context_between(start_date=exposure_start, end_date=end_date)
        return_panels = risk_model_repository.load_fast_return_panels_between(start_date=specific_seed_start, end_date=end_date)
        trade_dates = risk_model_repository.open_trade_dates(start_date=exposure_start, end_date=end_date)
        return cls(
            start_date=start_date,
            end_date=end_date,
            factor_rows=factor_rows,
            specific_rows=specific_rows,
            exposure_rows=exposure_rows,
            exposure_context_rows=exposure_context_rows,
            return_panels=return_panels,
            trade_dates=trade_dates,
        )

    def update_factor_rows(self, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            trade_date = pit_data_repository.date_value(row.get("trade_date"))
            factor = str(row.get("factor") or "")
            if trade_date is None or not factor:
                continue
            if trade_date not in self._factor_rows_by_date:
                self._factor_rows_by_date[trade_date] = {}
                insort(self._factor_dates, trade_date)
            self._factor_rows_by_date[trade_date][factor] = {
                "trade_date": trade_date,
                "factor": factor,
                "ret": row.get("ret"),
            }

    def update_specific_rows(self, trade_date: date, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            code = str(row.get("ts_code") or "").upper()
            if not code:
                continue
            if trade_date not in self._specific_rows_by_date:
                self._specific_rows_by_date[trade_date] = {}
                insort(self._specific_dates, trade_date)
            self._specific_rows_by_date[trade_date][code] = {
                **row,
                "trade_date": trade_date.isoformat(),
                "ts_code": code,
            }

    def factor_history(self, as_of: date) -> list[dict[str, Any]]:
        lower_bound = as_of - timedelta(days=RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS)
        start = bisect_right(self._factor_dates, lower_bound)
        end = bisect_right(self._factor_dates, as_of)
        rows: list[dict[str, Any]] = []
        for trade_date in self._factor_dates[start:end]:
            rows.extend(self._factor_rows_by_date[trade_date].values())
        return sorted(rows, key=lambda row: (row["trade_date"], row["factor"]))

    def specific_history(self, as_of: date) -> list[dict[str, Any]]:
        lower_bound = as_of - timedelta(days=RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS)
        start = bisect_right(self._specific_dates, lower_bound)
        end = bisect_left(self._specific_dates, as_of)
        rows: list[dict[str, Any]] = []
        for trade_date in self._specific_dates[start:end]:
            rows.extend(self._specific_rows_by_date[trade_date].values())
        return sorted(rows, key=lambda row: (row["trade_date"], row["ts_code"]))

    def persist_factor_returns(self, return_date: date) -> dict[str, Any]:
        result = self.factor_returns_result(return_date)
        if result.get("skipped"):
            return result
        rows_written = risk_model_repository.upsert_factor_returns(return_date, result)
        self.update_factor_rows(
            [
                {"trade_date": return_date, "factor": factor, "ret": ret}
                for factor, ret in ((result.get("factor_returns") or {}).get("all") or {}).items()
            ]
        )
        specific_returns_written = risk_model_repository.upsert_specific_returns(return_date, self.specific_returns_result(return_date))
        styles_used = sorted(result.get("factor_returns", {}).get("styles", {}).keys())
        return {
            "return_as_of": return_date.isoformat(),
            "exposure_as_of": result.get("exposure_as_of"),
            "rows_written": rows_written,
            "specific_returns_written": specific_returns_written,
            "n_obs": result.get("diagnostics", {}).get("n_obs"),
            "weighted_r2": result.get("diagnostics", {}).get("weighted_r2"),
            "styles_used": styles_used,
            "missing_styles": [factor for factor in STYLE_FACTORS if factor not in styles_used],
            "specific_returns": result.get("specific_returns", []),
            "bulk_cached": True,
        }

    def factor_returns_result(self, return_date: date) -> dict[str, Any]:
        exposure_date = self._previous_trade_date.get(return_date) or risk_model_repository.previous_trade_date(return_date)
        if exposure_date is None:
            return {"return_as_of": return_date.isoformat(), "skipped": True, "reason": "missing_previous_trade_date"}
        exposure_panel = self.exposure_panel(exposure_date)
        if exposure_panel is None:
            return {"return_as_of": return_date.isoformat(), "skipped": True, "reason": "missing_previous_exposures"}
        return_panel = self._return_panels.get(return_date) or risk_model_repository.load_fast_return_panel(return_date)
        rows = align_lagged_exposure_returns([exposure_panel], [return_panel])
        result = cross_section_factor_returns(rows)
        result["as_of"] = return_date.isoformat()
        result["exposure_as_of"] = exposure_date.isoformat()
        result["return_as_of"] = return_date.isoformat()
        return result

    def exposure_panel(self, as_of: date) -> dict[str, Any] | None:
        if as_of in self._exposure_panel_cache:
            return self._exposure_panel_cache[as_of]
        exposure_rows = self._exposure_rows_by_date.get(as_of) or []
        if not exposure_rows:
            self._exposure_panel_cache[as_of] = None
            return None
        grouped: dict[str, dict[str, Any]] = {}
        for row in exposure_rows:
            code = str(row.get("ts_code") or "").upper()
            context = self._context_by_date_code.get((as_of, code))
            if not context:
                continue
            item = grouped.setdefault(
                code,
                {
                    "ts_code": code,
                    "as_of": as_of.isoformat(),
                    "mcap": context.get("mcap"),
                    "industry_code": context.get("industry_code"),
                    "exposures": {},
                },
            )
            item["exposures"][str(row["factor"])] = row.get("value")
        panel = {"as_of": as_of.isoformat(), "rows": list(grouped.values())} if grouped else None
        self._exposure_panel_cache[as_of] = panel
        return panel

    def _seed_specific_rows(self, specific_rows: list[dict[str, Any]] | None) -> None:
        if specific_rows is not None:
            for row in specific_rows:
                trade_date = pit_data_repository.date_value(row.get("trade_date"))
                if trade_date is not None:
                    self.update_specific_rows(trade_date, [row])
            return
        lower_bound = self.start_date - timedelta(days=RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS)
        start = bisect_right(self._factor_dates, lower_bound)
        end = bisect_left(self._factor_dates, self.start_date)
        seed_dates = self._factor_dates[start:end]
        for return_date in seed_dates:
            self.update_specific_rows(return_date, self.specific_returns_result(return_date))

    def specific_returns_result(self, return_date: date) -> list[dict[str, Any]]:
        exposure_date = self._previous_trade_date.get(return_date) or risk_model_repository.previous_trade_date(return_date)
        if exposure_date is None:
            return []
        exposure_panel = self.exposure_panel(exposure_date)
        factor_rows = list((self._factor_rows_by_date.get(return_date) or {}).values())
        if exposure_panel is None or not factor_rows:
            return []
        returns_by_factor = {str(row.get("factor")): row.get("ret") for row in factor_rows if row.get("factor") is not None}
        return_panel = self._return_panels.get(return_date) or risk_model_repository.load_fast_return_panel(return_date)
        rows = align_lagged_exposure_returns([exposure_panel], [return_panel])
        out: list[dict[str, Any]] = []
        for row in rows:
            exposures = row.get("exposures") if isinstance(row.get("exposures"), dict) else {}
            industry_code = str(row.get("industry_code") or "")
            predicted = _float_or_zero(returns_by_factor.get("country"))
            predicted += _float_or_zero(returns_by_factor.get(f"industry:{industry_code}"))
            for factor in STYLE_FACTORS:
                value = exposures.get(factor)
                ret = returns_by_factor.get(f"style:{factor}")
                if value is None or ret is None:
                    continue
                predicted += float(value) * float(ret)
            actual = row.get("excess_ret")
            if actual is None:
                continue
            out.append(
                {
                    "trade_date": return_date.isoformat(),
                    "ts_code": row.get("ts_code"),
                    "industry_code": industry_code,
                    "specific_return": float(actual) - predicted,
                    "return": actual,
                    "predicted_return": predicted,
                }
            )
        return out




__all__ = [
    "RISK_MODEL_DAILY_GROUP",
    "RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS",
    "RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS",
    "preload_bulk_estimation_panel_store",
    "assemble_bulk_estimation_panel",
    "assemble_bulk_style_exposures",
    "assemble_daily_style_exposures_chunked",
    "_RiskHistoryCache",
    "_BulkRiskBatchContext",
]

# ── 底部 sibling 交叉 import(破环)──
from src.services.factor.risk_model_service_parts.compute import _date_or_raise, _float_or_zero  # noqa: E402
from src.services.factor.risk_model_service_parts.persist import _specific_return_history  # noqa: E402
