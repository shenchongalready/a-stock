from __future__ import annotations

from datetime import date
from typing import Any

import src.quant.attribution.pit as pit
from src.quant.portfolio_optimizer.pit_inputs import style_exposures
from src.repositories import pit_data_repository, risk_model_repository
from src.utils.coercion import to_float


def reconstructed_specific_returns(return_date: date | str) -> list[dict[str, Any]]:
    """Rebuild attribution specific returns from persisted X/f and qfq excess returns."""
    target = _date_or_raise(return_date, "return_date")
    exposure_date = risk_model_repository.previous_trade_date(target)
    if exposure_date is None:
        return []
    factor_rows = risk_model_repository.factor_returns_as_of(target, exact=True)
    factors = [str(row["factor"]) for row in factor_rows if row.get("factor")]
    factor_returns = [to_float(row.get("ret")) for row in factor_rows if row.get("factor")]
    if not factors or any(value is None for value in factor_returns):
        return []

    style_rows = risk_model_repository.factor_exposures_as_of(exposure_date, exact=True)
    styles = style_exposures(style_rows)
    returns = pit._return_map(risk_model_repository.load_fast_return_panel(target))
    codes = sorted(set(styles) & set(returns))
    context = risk_model_repository.load_exposure_panel_context(exposure_date, ts_codes=codes)
    out: list[dict[str, Any]] = []
    for code in codes:
        exposures = pit._exposures_for_code(code, factors=factors, styles=styles.get(code, {}), context=context.get(code, {}))
        specific = pit._specific_return(returns.get(code), exposures, factor_returns)
        if specific is None:
            continue
        predicted = float(returns[code]) - specific
        out.append(
            {
                "trade_date": target.isoformat(),
                "exposure_date": exposure_date.isoformat(),
                "ts_code": code,
                "industry_code": str((context.get(code) or {}).get("industry_code") or ""),
                "specific_return": specific,
                "return": returns[code],
                "predicted_return": predicted,
            }
        )
    return out


def verify_specific_returns_against_risk_model(
    return_dates: list[date | str],
    *,
    tolerance: float = 1e-9,
) -> dict[str, Any]:
    """Compare frozen specific_returns rows with live persisted-X/f reconstruction."""
    dates = [_date_or_raise(value, "return_date") for value in return_dates]
    by_date: list[dict[str, Any]] = []
    max_abs = 0.0
    total = 0
    errors: list[dict[str, Any]] = []
    for target in dates:
        frozen = {str(row["ts_code"]).upper(): row for row in risk_model_repository.specific_returns_for_date(target)}
        rebuilt = {str(row["ts_code"]).upper(): row for row in reconstructed_specific_returns(target)}
        date_errors: list[dict[str, Any]] = []
        for code in sorted(set(frozen) | set(rebuilt)):
            if code not in frozen or code not in rebuilt:
                date_errors.append({"ts_code": code, "reason": "missing_frozen" if code not in frozen else "missing_rebuilt"})
                continue
            diff = abs(float(frozen[code]["specific_return"]) - float(rebuilt[code]["specific_return"]))
            max_abs = max(max_abs, diff)
            total += 1
            if diff > tolerance:
                date_errors.append({"ts_code": code, "frozen": frozen[code]["specific_return"], "rebuilt": rebuilt[code]["specific_return"], "diff": diff})
        errors.extend({"trade_date": target.isoformat(), **error} for error in date_errors[:10])
        by_date.append(
            {
                "trade_date": target.isoformat(),
                "frozen_count": len(frozen),
                "rebuilt_count": len(rebuilt),
                "compared_count": len(set(frozen) & set(rebuilt)),
                "error_count": len(date_errors),
            }
        )
    return {
        "status": "ok" if not errors else "mismatch",
        "source": "persisted specific_returns vs rebuilt persisted-X/f/qfq excess return",
        "tolerance": tolerance,
        "dates": by_date,
        "compared_count": total,
        "max_abs_diff": max_abs,
        "errors": errors[:20],
    }


def _date_or_raise(value: date | str, name: str) -> date:
    parsed = pit_data_repository.date_value(value)
    if parsed is None:
        raise ValueError(f"invalid {name}: {value}")
    return parsed
