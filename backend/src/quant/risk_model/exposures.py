from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from src.config import risk_model_config as cfg
from src.quant.fundamental_ttm import cmra_cumulative_path
from src.utils.coercion import to_float


STYLE_FACTORS = cfg.RISK_MODEL_CNE5_STYLE_FACTORS


@dataclass(frozen=True)
class DescriptorSpec:
    name: str
    weight: float
    getter: Callable[[dict[str, Any]], float | None]


@dataclass(frozen=True)
class RawStyle:
    value: float | None
    coverage: dict[str, Any]


def size_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(rows, "size", [DescriptorSpec("ln_total_mv", 1.0, _ln_total_mv)])


def beta_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(rows, "beta", [DescriptorSpec("beta_252d_hl63", 1.0, _beta)])


def momentum_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(rows, "momentum", [DescriptorSpec("rstr_504d_lag21_hl126", 1.0, _momentum)])


def residual_volatility_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(
        rows,
        "residual_volatility",
        [
            DescriptorSpec("dastd_252d_hl42", 0.74, _dastd),
            DescriptorSpec("cmra_12m", 0.16, _cmra),
            DescriptorSpec("hsigma_252d_hl63", 0.10, _hsigma),
        ],
    )


def nonlinear_size_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(rows, "nonlinear_size", [DescriptorSpec("standardized_size_cubed", 1.0, _standardized_size_cubed(rows))])


def book_to_price_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(rows, "book_to_price", [DescriptorSpec("book_to_price", 1.0, lambda row: _safe_inverse(_raw_float(row, "pb")))])


def liquidity_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(
        rows,
        "liquidity",
        [
            DescriptorSpec("stom_21d", 0.35, lambda row: _turnover_log_sum(row, cfg.RISK_MODEL_CNE5_LIQUIDITY_STOM_DAYS)),
            DescriptorSpec("stoq_63d", 0.35, lambda row: _turnover_log_sum(row, cfg.RISK_MODEL_CNE5_LIQUIDITY_STOQ_DAYS)),
            DescriptorSpec("stoa_252d", 0.30, lambda row: _turnover_log_sum(row, cfg.RISK_MODEL_CNE5_LIQUIDITY_STOA_DAYS)),
        ],
    )


def earnings_yield_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(
        rows,
        "earnings_yield",
        [
            DescriptorSpec("etop_trailing", 0.50, lambda row: _safe_inverse(_raw_float(row, "pe_ttm"))),
            DescriptorSpec("cetop_cash", 0.30, _cash_earnings_to_price),
            DescriptorSpec("epfwd_forecast", 0.20, _forecast_earnings_to_price),
        ],
    )


def growth_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(
        rows,
        "growth",
        [
            DescriptorSpec("revenue_growth", 0.40, lambda row: _growth_value(row, "revenue_growth", "total_revenue_history")),
            DescriptorSpec("earnings_growth", 0.40, lambda row: _growth_value(row, "earnings_growth", "n_income_attr_p_history")),
            DescriptorSpec("eps_growth", 0.20, lambda row: _growth_value(row, "eps_growth", "eps_history")),
        ],
    )


def leverage_exposure(rows: list[dict[str, Any]]) -> dict[str, RawStyle]:
    return _combine_descriptors(
        rows,
        "leverage",
        [
            DescriptorSpec("mlev_market_leverage", 0.38, _market_leverage),
            DescriptorSpec("dtoa_debt_to_assets", 0.35, _debt_to_assets),
            DescriptorSpec("blev_book_leverage", 0.27, _book_leverage),
        ],
    )


def build_style_exposures(panel: dict[str, Any]) -> dict[str, Any]:
    rows = [row for row in panel.get("rows", []) if row.get("in_universe")]
    mcap = {str(row.get("ts_code")): _mcap(row) for row in rows}
    raw_styles = {
        "size": size_exposure(rows),
        "beta": beta_exposure(rows),
        "momentum": momentum_exposure(rows),
        "residual_volatility": residual_volatility_exposure(rows),
        "nonlinear_size": nonlinear_size_exposure(rows),
        "book_to_price": book_to_price_exposure(rows),
        "liquidity": liquidity_exposure(rows),
        "earnings_yield": earnings_yield_exposure(rows),
        "growth": growth_exposure(rows),
        "leverage": leverage_exposure(rows),
    }

    style_values: dict[str, dict[str, float | None]] = {
        factor: {code: item.value for code, item in values.items()} for factor, values in raw_styles.items()
    }
    style_values["size"] = _standardize_style(style_values["size"], mcap)
    style_values["beta"] = _orthogonalized_style(style_values["beta"], {"size": style_values["size"]}, mcap)
    style_values["momentum"] = _standardize_style(style_values["momentum"], mcap)
    style_values["residual_volatility"] = _orthogonalized_style(
        style_values["residual_volatility"],
        {"beta": style_values["beta"], "size": style_values["size"]},
        mcap,
    )
    style_values["nonlinear_size"] = _orthogonalized_style(style_values["nonlinear_size"], {"size": style_values["size"]}, mcap)
    style_values["book_to_price"] = _standardize_style(style_values["book_to_price"], mcap)
    style_values["liquidity"] = _orthogonalized_style(style_values["liquidity"], {"size": style_values["size"]}, mcap)
    style_values["earnings_yield"] = _standardize_style(style_values["earnings_yield"], mcap)
    style_values["growth"] = _standardize_style(style_values["growth"], mcap)
    style_values["leverage"] = _standardize_style(style_values["leverage"], mcap)

    output_rows: list[dict[str, Any]] = []
    for row in rows:
        code = str(row.get("ts_code"))
        exposures = {factor: style_values[factor].get(code) for factor in STYLE_FACTORS}
        coverage = {factor: raw_styles[factor][code].coverage for factor in STYLE_FACTORS if code in raw_styles[factor]}
        output_rows.append(
            {
                "ts_code": code,
                "as_of": row.get("as_of"),
                "mcap": mcap.get(code),
                "industry_code": row.get("industry_code"),
                "exposures": exposures,
                "coverage": coverage,
                "missing_factors": [factor for factor, value in exposures.items() if value is None],
            }
        )

    return {
        "as_of": panel.get("as_of"),
        "factors": list(STYLE_FACTORS),
        "rows": output_rows,
        "diagnostics": _style_diagnostics(style_values, mcap),
        "method": "CNE5 style exposures: descriptor-level robust standardization, missing-descriptor reweighting, cap-weighted style standardization, CNE5 orthogonalization",
    }


def _combine_descriptors(rows: list[dict[str, Any]], style: str, specs: list[DescriptorSpec]) -> dict[str, RawStyle]:
    descriptor_values: dict[str, dict[str, float | None]] = {}
    for spec in specs:
        raw = {str(row.get("ts_code")): spec.getter(row) for row in rows}
        descriptor_values[spec.name] = _standardize_descriptor(raw)

    result: dict[str, RawStyle] = {}
    total_weight = sum(spec.weight for spec in specs if spec.weight > 0)
    for row in rows:
        code = str(row.get("ts_code"))
        available: list[tuple[float, float]] = []
        missing: list[str] = []
        for spec in specs:
            value = descriptor_values[spec.name].get(code)
            if value is None:
                missing.append(spec.name)
            else:
                available.append((value, spec.weight))
        used_weight = sum(weight for _, weight in available)
        value = None if used_weight <= 0 else sum(value * weight / used_weight for value, weight in available)
        result[code] = RawStyle(
            value=value,
            coverage={
                "style": style,
                "available_weight": used_weight,
                "total_weight": total_weight,
                "ratio": used_weight / total_weight if total_weight > 0 else 0.0,
                "missing_descriptors": missing,
                "reweighted": bool(missing and used_weight > 0),
            },
        )
    return result


def _standardize_descriptor(values: dict[str, float | None]) -> dict[str, float | None]:
    return _standardize_style(values, {code: 1.0 for code in values})


def _standardize_style(values: dict[str, float | None], mcap: dict[str, float | None], *, winsorize: bool = True) -> dict[str, float | None]:
    clipped = _winsorize(values) if winsorize else dict(values)
    valid = {code: value for code, value in clipped.items() if value is not None}
    if len(valid) < 2:
        return {code: None for code in values}
    mean = _weighted_mean([(valid[code], mcap.get(code) or 0.0) for code in valid])
    if mean is None:
        mean = sum(valid.values()) / len(valid)
    centered = {code: value - mean for code, value in valid.items()}
    std = _simple_std(list(centered.values()))
    if std in (None, 0):
        return {code: None for code in values}
    return {code: (centered[code] / std if code in centered else None) for code in values}


def _orthogonalized_style(values: dict[str, float | None], bases: dict[str, dict[str, float | None]], mcap: dict[str, float | None]) -> dict[str, float | None]:
    codes = [
        code
        for code, value in values.items()
        if value is not None and all(base.get(code) is not None for base in bases.values()) and (mcap.get(code) or 0) > 0
    ]
    if len(codes) <= len(bases) + 1:
        return _standardize_style(values, mcap)
    y = np.array([float(values[code]) for code in codes], dtype=float)
    x_cols = [np.ones(len(codes), dtype=float)]
    x_cols.extend(np.array([float(base[code]) for code in codes], dtype=float) for base in bases.values())
    x = np.column_stack(x_cols)
    w = np.sqrt(np.array([float(mcap[code] or 0.0) for code in codes], dtype=float))
    beta = np.linalg.lstsq(x * w[:, None], y * w, rcond=None)[0]
    residual = y - x @ beta
    orthogonalized = {code: values.get(code) for code in values}
    for code, resid in zip(codes, residual):
        orthogonalized[code] = float(resid)
    return _standardize_style(orthogonalized, mcap, winsorize=False)


def _style_diagnostics(style_values: dict[str, dict[str, float | None]], mcap: dict[str, float | None]) -> dict[str, Any]:
    diagnostics: dict[str, Any] = {}
    orthogonalized_to = {
        "beta": ["size"],
        "residual_volatility": ["beta", "size"],
        "nonlinear_size": ["size"],
        "liquidity": ["size"],
    }
    for factor, values in style_values.items():
        valid = [(code, value) for code, value in values.items() if value is not None]
        diagnostics[factor] = {
            "coverage_count": len(valid),
            "weighted_mean": _weighted_mean([(float(value), mcap.get(code) or 0.0) for code, value in valid]),
            "std": _simple_std([float(value) for _, value in valid]),
            "orthogonalized_to": orthogonalized_to.get(factor, []),
        }
    return diagnostics


def _winsorize(values: dict[str, float | None]) -> dict[str, float | None]:
    valid = np.array([value for value in values.values() if value is not None], dtype=float)
    if valid.size < 3:
        return dict(values)
    median = float(np.median(valid))
    mad = float(np.median(np.abs(valid - median)))
    if mad <= 0:
        std = float(np.std(valid, ddof=0))
        if std <= 0:
            return dict(values)
        low = median - cfg.RISK_MODEL_CNE5_WINSOR_MAD_MULTIPLIER * std
        high = median + cfg.RISK_MODEL_CNE5_WINSOR_MAD_MULTIPLIER * std
    else:
        low = median - cfg.RISK_MODEL_CNE5_WINSOR_MAD_MULTIPLIER * mad
        high = median + cfg.RISK_MODEL_CNE5_WINSOR_MAD_MULTIPLIER * mad
    return {code: (min(max(value, low), high) if value is not None else None) for code, value in values.items()}


def _ln_total_mv(row: dict[str, Any]) -> float | None:
    value = _raw_float(row, "total_mv")
    return math.log(value) if value is not None and value > 0 else None


def _beta(row: dict[str, Any]) -> float | None:
    direct = _raw_float(row, "beta_252d_hl63")
    if direct is not None:
        return direct
    excess, market = _aligned_excess_and_market(row, cfg.RISK_MODEL_CNE5_BETA_WINDOW_DAYS)
    if len(excess) < 20:
        return None
    weights = _ewma_weights(len(excess), cfg.RISK_MODEL_CNE5_BETA_HALFLIFE_DAYS)
    market_mean = _weighted_numpy_mean(market, weights)
    excess_mean = _weighted_numpy_mean(excess, weights)
    covariance = float(np.sum(weights * (market - market_mean) * (excess - excess_mean)))
    variance = float(np.sum(weights * (market - market_mean) ** 2))
    return covariance / variance if variance > 0 else None


def _momentum(row: dict[str, Any]) -> float | None:
    direct = _raw_float(row, "rstr_504d_lag21_hl126")
    if direct is not None:
        return direct
    history = _excess_history(row)
    lag = cfg.RISK_MODEL_CNE5_MOMENTUM_LAG_DAYS
    window = cfg.RISK_MODEL_CNE5_MOMENTUM_WINDOW_DAYS
    if len(history) <= lag + 20:
        return None
    series = np.array(history[-(window + lag) : -lag], dtype=float)
    weights = _ewma_weights(len(series), cfg.RISK_MODEL_CNE5_MOMENTUM_HALFLIFE_DAYS)
    return float(np.sum(series * weights))


def _dastd(row: dict[str, Any]) -> float | None:
    direct = _raw_float(row, "dastd_252d_hl42")
    if direct is not None:
        return direct
    history = _excess_history(row)[-cfg.RISK_MODEL_CNE5_RESIDVOL_WINDOW_DAYS :]
    if len(history) < 20:
        return None
    values = np.array(history, dtype=float)
    weights = _ewma_weights(len(values), cfg.RISK_MODEL_CNE5_RESIDVOL_HALFLIFE_DAYS)
    mean = _weighted_numpy_mean(values, weights)
    return float(np.sqrt(np.sum(weights * (values - mean) ** 2)))


def _cmra(row: dict[str, Any]) -> float | None:
    direct = _raw_float(row, "cmra_12m")
    if direct is not None:
        return direct
    return cmra_cumulative_path(
        _excess_history(row),
        month_count=cfg.RISK_MODEL_CNE5_CMRA_MONTHS,
        sessions_per_month=21,
        min_samples=42,
    )


def _hsigma(row: dict[str, Any]) -> float | None:
    direct = _raw_float(row, "hsigma_252d_hl63")
    if direct is not None:
        return direct
    excess, market = _aligned_excess_and_market(row, cfg.RISK_MODEL_CNE5_BETA_WINDOW_DAYS)
    if len(excess) < 20:
        return None
    beta = _beta(row)
    if beta is None:
        return None
    residual = excess - beta * market
    return float(np.std(residual, ddof=0))


def _standardized_size_cubed(rows: list[dict[str, Any]]) -> Callable[[dict[str, Any]], float | None]:
    raw = {str(row.get("ts_code")): _ln_total_mv(row) for row in rows}
    mcap = {str(row.get("ts_code")): _mcap(row) for row in rows}
    standardized = _standardize_style(raw, mcap)

    def getter(row: dict[str, Any]) -> float | None:
        value = standardized.get(str(row.get("ts_code")))
        return value**3 if value is not None else None

    return getter


def _turnover_log_sum(row: dict[str, Any], window: int) -> float | None:
    direct_by_window = {
        cfg.RISK_MODEL_CNE5_LIQUIDITY_STOM_DAYS: "stom_21d",
        cfg.RISK_MODEL_CNE5_LIQUIDITY_STOQ_DAYS: "stoq_63d",
        cfg.RISK_MODEL_CNE5_LIQUIDITY_STOA_DAYS: "stoa_252d",
    }
    direct_name = direct_by_window.get(window)
    direct = _raw_float(row, direct_name) if direct_name else None
    if direct is not None:
        return direct
    history = _history(row, "turnover_history")
    if len(history) < max(1, min(window, 5)):
        single = _raw_float(row, "turnover_rate")
        return math.log1p(single) if single is not None and single >= 0 else None
    total = sum(max(value, 0.0) for value in history[-window:])
    return math.log1p(total)


def _cash_earnings_to_price(row: dict[str, Any]) -> float | None:
    cash = _raw_float(row, "ttm_n_cashflow_act")
    mcap = _mcap(row)
    return cash / mcap if cash is not None and mcap not in (None, 0) else None


def _forecast_earnings_to_price(row: dict[str, Any]) -> float | None:
    eps = _raw_float(row, "eps_forecast")
    price = _raw_float(row, "close") or _raw_float(row, "price")
    return eps / price if eps is not None and price not in (None, 0) else None


def _growth_value(row: dict[str, Any], direct_name: str, _history_name: str) -> float | None:
    direct = _raw_float(row, direct_name)
    return direct


def _market_leverage(row: dict[str, Any]) -> float | None:
    debt = _raw_float(row, "total_liab")
    mcap = _mcap(row)
    return (mcap + debt) / mcap if debt is not None and mcap not in (None, 0) else None


def _debt_to_assets(row: dict[str, Any]) -> float | None:
    direct = _raw_float(row, "debt_to_assets")
    if direct is not None:
        return direct / 100.0 if direct > 1.5 else direct
    debt = _raw_float(row, "total_liab")
    assets = _raw_float(row, "total_assets")
    return debt / assets if debt is not None and assets not in (None, 0) else None


def _book_leverage(row: dict[str, Any]) -> float | None:
    debt = _raw_float(row, "total_liab")
    equity = _raw_float(row, "total_hldr_eqy_inc_min_int")
    return (equity + debt) / equity if debt is not None and equity not in (None, 0) else None


def _aligned_excess_and_market(row: dict[str, Any], window: int) -> tuple[np.ndarray, np.ndarray]:
    excess = _excess_history(row)
    market = _history(row, "market_return_history")
    n = min(len(excess), len(market), max(int(window), 1))
    if n <= 0:
        return np.array([], dtype=float), np.array([], dtype=float)
    return np.array(excess[-n:], dtype=float), np.array(market[-n:], dtype=float)


def _excess_history(row: dict[str, Any]) -> list[float]:
    direct = _history(row, "excess_return_history")
    if direct:
        return direct
    returns = _history(row, "return_history")
    market = _history(row, "market_return_history")
    n = min(len(returns), len(market))
    return [returns[-n + idx] - market[-n + idx] for idx in range(n)] if n > 0 else []


def _history(row: dict[str, Any], name: str) -> list[float]:
    value = _raw(row, name)
    if not isinstance(value, (list, tuple)):
        return []
    out: list[float] = []
    for item in value:
        parsed = to_float(item)
        if parsed is not None and math.isfinite(parsed):
            out.append(parsed)
    return out


def _raw_float(row: dict[str, Any], name: str) -> float | None:
    value = _raw(row, name)
    parsed = to_float(value)
    return parsed if parsed is not None and math.isfinite(parsed) else None


def _raw(row: dict[str, Any], name: str) -> Any:
    raw = row.get("raw_descriptors")
    if isinstance(raw, dict) and name in raw:
        return raw.get(name)
    return row.get(name)


def _mcap(row: dict[str, Any]) -> float | None:
    value = row.get("mcap")
    if value is None:
        value = _raw(row, "total_mv")
    parsed = to_float(value)
    return parsed if parsed is not None and parsed > 0 else None


def _safe_inverse(value: float | None) -> float | None:
    return 1.0 / value if value not in (None, 0) else None


def _ewma_weights(length: int, halflife: int) -> np.ndarray:
    if length <= 0:
        return np.array([], dtype=float)
    age = np.arange(length - 1, -1, -1, dtype=float)
    weights = np.power(0.5, age / max(float(halflife), 1.0))
    return weights / weights.sum()


def _weighted_numpy_mean(values: np.ndarray, weights: np.ndarray) -> float:
    return float(np.sum(values * weights) / np.sum(weights))


def _weighted_mean(values: list[tuple[float, float]]) -> float | None:
    total = sum(weight for _, weight in values if weight > 0)
    if total <= 0:
        return None
    return sum(value * weight for value, weight in values if weight > 0) / total


def _simple_std(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    std = float(np.std(np.array(values, dtype=float), ddof=0))
    return std if std > 0 else None
