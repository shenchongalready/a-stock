from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.quant.risk_model.regression import align_lagged_exposure_returns, cross_section_factor_returns
from src.repositories import risk_model_repository
from src.services import risk_model_service


DEFAULT_START = date(2022, 7, 29)
DEFAULT_TARGET = date(2022, 8, 12)
DEFAULT_END = date(2023, 12, 29)
DEFAULT_TOLERANCE = 1e-9


def _date_value(value: Any) -> date | None:
    return risk_model_repository.pit_data_repository.date_value(value)


def _row_date(row: dict[str, Any]) -> date | None:
    return _date_value(row.get("trade_date") or row.get("as_of"))


def _row_dates(rows: list[dict[str, Any]]) -> set[date]:
    return {value for row in rows if (value := _row_date(row)) is not None}


def _rows_for_window(
    rows: list[dict[str, Any]],
    *,
    lower: date,
    upper: date,
    include_upper: bool,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        row_date = _row_date(row)
        if row_date is None:
            continue
        if lower < row_date and (row_date <= upper if include_upper else row_date < upper):
            out.append(row)
    return out


def _merge_factor_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[date, str], dict[str, Any]] = {}
    for row in rows:
        row_date = _row_date(row)
        factor = str(row.get("factor") or "")
        if row_date is None or not factor:
            continue
        merged[(row_date, factor)] = {
            "trade_date": row_date,
            "factor": factor,
            "ret": row.get("ret"),
        }
    return sorted(merged.values(), key=lambda row: (row["trade_date"], row["factor"]))


def _covariance_map(rows: list[dict[str, Any]]) -> dict[tuple[str, str], float | None]:
    return {(str(row["factor_i"]), str(row["factor_j"])): row.get("cov") for row in rows}


def _specific_map(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    return {str(row["ts_code"]).upper(): row.get("variance") for row in rows}


def _compare_numeric(left: dict[Any, Any], right: dict[Any, Any], *, tolerance: float) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    left_keys = set(left)
    right_keys = set(right)
    for key in sorted(left_keys - right_keys, key=str)[:20]:
        errors.append({"key": str(key), "error": "missing_new", "old": left[key]})
    for key in sorted(right_keys - left_keys, key=str)[:20]:
        errors.append({"key": str(key), "error": "extra_new", "new": right[key]})
    max_abs = 0.0
    for key in sorted(left_keys & right_keys, key=str):
        old = left[key]
        new = right[key]
        if old is None or new is None:
            if old is not None or new is not None:
                errors.append({"key": str(key), "old": old, "new": new, "abs": None})
            continue
        diff = abs(float(old) - float(new))
        max_abs = max(max_abs, diff)
        if diff > tolerance and len(errors) < 20:
            errors.append({"key": str(key), "old": old, "new": new, "abs": diff})
    return {"count": len(left_keys | right_keys), "max_abs": max_abs, "errors": errors}


def _capture_forecast(fn: Callable[[], dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    captured: dict[str, list[dict[str, Any]]] = {"covariance": [], "specific": []}
    original_cov = risk_model_repository.upsert_factor_covariance
    original_specific = risk_model_repository.upsert_specific_risk

    def fake_covariance(trade_date: date, covariance_result: dict[str, Any]) -> int:
        captured["covariance"] = list(covariance_result.get("covariance_rows") or [])
        return len(captured["covariance"])

    def fake_specific(trade_date: date, specific_result: dict[str, Any]) -> int:
        captured["specific"] = list(specific_result.get("rows") or [])
        return len(captured["specific"])

    risk_model_repository.upsert_factor_covariance = fake_covariance  # type: ignore[assignment]
    risk_model_repository.upsert_specific_risk = fake_specific  # type: ignore[assignment]
    try:
        result = fn()
    finally:
        risk_model_repository.upsert_factor_covariance = original_cov  # type: ignore[assignment]
        risk_model_repository.upsert_specific_risk = original_specific  # type: ignore[assignment]
    return result, captured["covariance"], captured["specific"]


def _compute_old_factor_result(return_date: date) -> dict[str, Any]:
    exposure_date = risk_model_repository.previous_trade_date(return_date)
    if exposure_date is None:
        return {"return_as_of": return_date.isoformat(), "skipped": True, "reason": "missing_previous_trade_date"}
    exposure_panel = risk_model_service._persisted_exposure_panel(exposure_date)
    if exposure_panel is None:
        return {"return_as_of": return_date.isoformat(), "skipped": True, "reason": "missing_previous_exposures"}
    return_panel = risk_model_repository.load_fast_return_panel(return_date)
    rows = align_lagged_exposure_returns([exposure_panel], [return_panel])
    result = cross_section_factor_returns(rows)
    result["as_of"] = return_date.isoformat()
    result["exposure_as_of"] = exposure_date.isoformat()
    result["return_as_of"] = return_date.isoformat()
    return result


def _factor_rows_from_result(return_date: date, result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"trade_date": return_date, "factor": factor, "ret": ret}
        for factor, ret in ((result.get("factor_returns") or {}).get("all") or {}).items()
    ]


def _specific_returns_from_factor_rows(
    *,
    return_date: date,
    exposure_panel: dict[str, Any] | None,
    return_panel: dict[str, Any],
    factor_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if exposure_panel is None or not factor_rows:
        return []
    returns_by_factor = {
        str(row.get("factor")): row.get("ret")
        for row in factor_rows
        if row.get("factor") is not None
    }
    rows = align_lagged_exposure_returns([exposure_panel], [return_panel])
    out: list[dict[str, Any]] = []
    for row in rows:
        exposures = row.get("exposures") if isinstance(row.get("exposures"), dict) else {}
        industry_code = str(row.get("industry_code") or "")
        predicted = risk_model_service._float_or_zero(returns_by_factor.get("country"))
        predicted += risk_model_service._float_or_zero(returns_by_factor.get(f"industry:{industry_code}"))
        for factor in risk_model_service.STYLE_FACTORS:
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


def _compute_old_specific_result(return_date: date, factor_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    exposure_date = risk_model_repository.previous_trade_date(return_date)
    exposure_panel = risk_model_service._persisted_exposure_panel(exposure_date) if exposure_date is not None else None
    return_panel = risk_model_repository.load_fast_return_panel(return_date)
    return _specific_returns_from_factor_rows(
        return_date=return_date,
        exposure_panel=exposure_panel,
        return_panel=return_panel,
        factor_rows=factor_rows,
    )


def _load_or_compute_old_seed(start: date, cache_dir: Path | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cache_path = cache_dir / f"rp5_verify_old_seed_{start:%Y%m%d}.pkl" if cache_dir else None
    if cache_path and cache_path.exists():
        started = time.perf_counter()
        with cache_path.open("rb") as handle:
            seed = pickle.load(handle)
        return seed, {
            "stage": "old_seed_specific_history_cache_load",
            "seconds": round(time.perf_counter() - started, 3),
            "rows": len(seed),
            "cache": str(cache_path),
        }
    started = time.perf_counter()
    seed = risk_model_service._specific_return_history(start)
    payload = {
        "stage": "old_seed_specific_history_db_recompute",
        "seconds": round(time.perf_counter() - started, 3),
        "rows": len(seed),
    }
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        with cache_path.open("wb") as handle:
            pickle.dump(seed, handle)
        payload["cache"] = str(cache_path)
    return seed, payload


def verify_in_batch_equivalence(
    *,
    start: date,
    target: date,
    end: date,
    tolerance: float = DEFAULT_TOLERANCE,
    cache_dir: Path | None = None,
) -> dict[str, Any]:
    trade_dates = risk_model_repository.open_trade_dates(start_date=start, end_date=target)
    if target not in trade_dates or len(trade_dates) < 10:
        raise ValueError(f"target must be at least the 10th in-batch trade date: {trade_dates}")

    timings: list[dict[str, Any]] = []
    started = time.perf_counter()
    context = risk_model_service._BulkRiskBatchContext.load(start, end)
    timings.append({"stage": "new_context_load", "seconds": round(time.perf_counter() - started, 3)})

    new_current_specific: list[dict[str, Any]] = []
    new_factor_result: dict[str, Any] | None = None
    for trade_date in trade_dates:
        result = context.factor_returns_result(trade_date)
        if result.get("skipped"):
            raise RuntimeError(f"new path skipped {trade_date}: {result}")
        context.update_factor_rows(_factor_rows_from_result(trade_date, result))
        current_specific = list(result.get("specific_returns") or [])
        history_specific = context.specific_returns_result(trade_date)
        if trade_date == target:
            new_current_specific = current_specific
            new_factor_result = result
            break
        context.update_specific_rows(trade_date, history_specific)

    new_factor_history = context.factor_history(target)
    new_specific_history = context.specific_history(target)
    started = time.perf_counter()
    new_result, new_covariance_rows, new_specific_rows = _capture_forecast(
        lambda: risk_model_service._persist_risk_forecast_from_history(
            target,
            factor_history=new_factor_history,
            specific_history=new_specific_history,
            current_specific_returns=new_current_specific,
        )
    )
    timings.append({"stage": "new_final_risk_from_rolled_context", "seconds": round(time.perf_counter() - started, 3)})

    old_seed_specific, seed_timing = _load_or_compute_old_seed(start, cache_dir)
    timings.append(seed_timing)

    old_in_batch_factor_rows: list[dict[str, Any]] = []
    old_in_batch_specific_rows: list[dict[str, Any]] = []
    old_current_specific: list[dict[str, Any]] = []
    for trade_date in trade_dates:
        result = _compute_old_factor_result(trade_date)
        if result.get("skipped"):
            raise RuntimeError(f"old path skipped {trade_date}: {result}")
        factor_rows = _factor_rows_from_result(trade_date, result)
        old_in_batch_factor_rows.extend(factor_rows)
        current_specific = list(result.get("specific_returns") or [])
        history_specific = _compute_old_specific_result(trade_date, factor_rows)
        if trade_date == target:
            old_current_specific = current_specific
            break
        old_in_batch_specific_rows.extend({**row, "trade_date": trade_date.isoformat()} for row in history_specific)

    factor_lower = target - timedelta(days=risk_model_service.RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS)
    specific_lower = target - timedelta(days=risk_model_service.RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS)
    old_db_factor_history = risk_model_repository.factor_returns_history(
        target,
        lookback_days=risk_model_service.RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS,
    )
    old_factor_history = _merge_factor_rows(
        _rows_for_window(
            old_db_factor_history + old_in_batch_factor_rows,
            lower=factor_lower,
            upper=target,
            include_upper=True,
        )
    )
    old_specific_history = _rows_for_window(
        old_seed_specific + old_in_batch_specific_rows,
        lower=specific_lower,
        upper=target,
        include_upper=False,
    )

    original_factor_history = risk_model_repository.factor_returns_history
    original_specific_history = risk_model_service._specific_return_history

    def fake_factor_history(as_of: date, *, lookback_days: int = 252) -> list[dict[str, Any]]:
        if as_of == target and lookback_days == risk_model_service.RISK_MODEL_FACTOR_RETURN_HISTORY_DAYS:
            return old_factor_history
        return original_factor_history(as_of, lookback_days=lookback_days)

    def fake_specific_history(as_of: date) -> list[dict[str, Any]]:
        if as_of == target:
            return list(old_specific_history)
        return original_specific_history(as_of)

    risk_model_repository.factor_returns_history = fake_factor_history  # type: ignore[assignment]
    risk_model_service._specific_return_history = fake_specific_history  # type: ignore[assignment]
    try:
        started = time.perf_counter()
        old_result, old_covariance_rows, old_specific_rows = _capture_forecast(
            lambda: risk_model_service.persist_risk_forecast(target, current_specific_returns=old_current_specific)
        )
    finally:
        risk_model_repository.factor_returns_history = original_factor_history  # type: ignore[assignment]
        risk_model_service._specific_return_history = original_specific_history  # type: ignore[assignment]
    timings.append({"stage": "old_final_risk_runtime_equivalent", "seconds": round(time.perf_counter() - started, 3)})

    seed_lower = start - timedelta(days=risk_model_service.RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS)
    new_seed_dates = {
        trade_date
        for (trade_date, _code) in context._specific_rows
        if seed_lower < trade_date < start
    }
    old_seed_dates = set(
        risk_model_repository.factor_return_dates(
            start,
            lookback_days=risk_model_service.RISK_MODEL_SPECIFIC_RETURN_HISTORY_DAYS,
        )
    )
    old_seed_dates.discard(start)
    old_seed_dates = {item for item in old_seed_dates if seed_lower < item < start}

    def membership_payload(old_dates: set[date], new_dates: set[date]) -> dict[str, Any]:
        sorted_new = sorted(new_dates)
        return {
            "old_count": len(old_dates),
            "new_count": len(new_dates),
            "old_minus_new": [item.isoformat() for item in sorted(old_dates - new_dates)],
            "new_minus_old": [item.isoformat() for item in sorted(new_dates - old_dates)],
            "first3": [item.isoformat() for item in sorted_new[:3]],
            "last3": [item.isoformat() for item in sorted_new[-3:]],
        }

    summary = {
        "as_of": target.isoformat(),
        "batch_start": start.isoformat(),
        "batch_end": end.isoformat(),
        "in_batch_prior_dates": [item.isoformat() for item in trade_dates if item < target],
        "new_factor_result_n_obs": (new_factor_result or {}).get("diagnostics", {}).get("n_obs"),
        "new_result": new_result,
        "old_result": old_result,
        "final_output_equivalence": {
            "factor_covariance": _compare_numeric(
                _covariance_map(old_covariance_rows),
                _covariance_map(new_covariance_rows),
                tolerance=tolerance,
            ),
            "specific_risk": _compare_numeric(
                _specific_map(old_specific_rows),
                _specific_map(new_specific_rows),
                tolerance=tolerance,
            ),
        },
        "window_membership": {
            "factor_history": membership_payload(_row_dates(old_factor_history), _row_dates(new_factor_history)),
            "specific_history": membership_payload(_row_dates(old_specific_history), _row_dates(new_specific_history)),
            "seed_specific": membership_payload(old_seed_dates, new_seed_dates),
        },
        "timings": timings,
        "tolerance": tolerance,
    }

    has_errors = any(item["errors"] for item in summary["final_output_equivalence"].values())
    has_date_diff = any(
        item["old_minus_new"] or item["new_minus_old"]
        for item in summary["window_membership"].values()
    )
    summary["status"] = "PASS" if not has_errors and not has_date_diff else "FAIL"
    return summary


def _parse_date(value: str) -> date:
    return date.fromisoformat(value)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify RP-5 in-batch rolling risk history equivalence against the old DB path.")
    parser.add_argument("--start", type=_parse_date, default=DEFAULT_START)
    parser.add_argument("--target", type=_parse_date, default=DEFAULT_TARGET)
    parser.add_argument("--end", type=_parse_date, default=DEFAULT_END)
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    parser.add_argument("--cache-dir", type=Path, default=Path("/tmp"))
    args = parser.parse_args()

    summary = verify_in_batch_equivalence(
        start=args.start,
        target=args.target,
        end=args.end,
        tolerance=args.tolerance,
        cache_dir=args.cache_dir,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
