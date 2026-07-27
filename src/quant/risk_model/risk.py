from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

import numpy as np

from src.config import risk_model_config as cfg
from src.quant.risk_model.ewma import ewma_variance as _ewma_variance
from src.quant.risk_model.ewma import ewma_weights as _ewma_weights
from src.quant.risk_model.specific_risk import specific_risk
from src.utils.coercion import to_float
from src.utils.dates import iso_date_value as _date_value


FACTOR_COVARIANCE_MIN_COMPLETE_OBSERVATIONS = 20
FACTOR_COVARIANCE_MIN_DIAGONAL_VARIANCE = 1e-12
FACTOR_COVARIANCE_MIN_MEDIAN_DIAGONAL_VARIANCE = 1e-8
FACTOR_COVARIANCE_MIN_DIAGONAL_TO_MEDIAN_RATIO = 0.01


def factor_covariance(
    factor_returns: list[dict[str, Any]],
    *,
    variance_halflife: int = cfg.RISK_MODEL_CNE5_FACTOR_VARIANCE_HALFLIFE_DAYS,
    correlation_halflife: int = cfg.RISK_MODEL_CNE5_FACTOR_CORRELATION_HALFLIFE_DAYS,
    newey_west_lags: int = cfg.RISK_MODEL_CNE5_NEWEY_WEST_LAGS,
) -> dict[str, Any]:
    """Estimate CNE5-style factor covariance from factor-return history.

    Variances use a shorter EWMA half-life (84d default), correlations use a
    longer EWMA half-life (252d default), and optional Newey-West lag terms
    adjust for factor-return autocorrelation.  The final matrix is projected to
    the nearest positive semidefinite matrix to keep downstream optimizers sane.
    """
    dates, factors, matrix = _factor_return_matrix(factor_returns)
    if len(dates) < 2 or len(factors) < 1:
        raise ValueError("not enough factor return history for covariance")
    var_vector = _ewma_variance_vector(matrix, int(variance_halflife))
    corr_cov = _ewma_covariance_matrix(matrix, int(correlation_halflife))
    corr = _correlation_from_covariance(corr_cov)
    base_cov = corr * np.sqrt(np.outer(var_vector, var_vector))
    if int(newey_west_lags) > 0:
        nw_cov = _newey_west_adjustment(matrix, int(correlation_halflife), int(newey_west_lags))
        cov = base_cov + nw_cov
    else:
        nw_cov = np.zeros_like(base_cov)
        cov = base_cov
    cov = _symmetrize(cov)
    projected, psd = _project_psd(cov)
    _raise_if_degenerate_covariance(
        raw_covariance=cov,
        covariance=projected,
        factors=factors,
        observations=len(dates),
    )
    diagnostics = _covariance_diagnostics(
        raw_covariance=cov,
        covariance=projected,
        nw_adjustment=nw_cov,
        factors=factors,
        dates=dates,
        variance_halflife=int(variance_halflife),
        correlation_halflife=int(correlation_halflife),
        newey_west_lags=int(newey_west_lags),
    )
    diagnostics["psd_projection_applied"] = psd
    return {
        "as_of": dates[-1].isoformat(),
        "factors": factors,
        "covariance": _matrix_dict(projected, factors),
        "covariance_rows": _covariance_rows(projected, factors, dates[-1]),
        "diagnostics": diagnostics,
        "method": "CNE5 factor covariance: EWMA variance hl84, EWMA correlation hl252, Newey-West autocorrelation adjustment, PSD projection",
    }


def covariance_frobenius_change(left: dict[str, Any], right: dict[str, Any]) -> float | None:
    left_factors = list(left.get("factors") or [])
    right_factors = list(right.get("factors") or [])
    factors = [factor for factor in left_factors if factor in set(right_factors)]
    if not factors:
        return None
    left_matrix = np.asarray([[left["covariance"][i][j] for j in factors] for i in factors], dtype=float)
    right_matrix = np.asarray([[right["covariance"][i][j] for j in factors] for i in factors], dtype=float)
    return float(np.linalg.norm(right_matrix - left_matrix, ord="fro"))


def _factor_return_matrix(rows: list[dict[str, Any]]) -> tuple[list[date], list[str], np.ndarray]:
    by_date: dict[date, dict[str, float]] = defaultdict(dict)
    factors: set[str] = set()
    for row in rows:
        trade_date = _date_value(row.get("trade_date") or row.get("as_of"))
        if trade_date is None:
            continue
        if row.get("factor") is not None:
            factor = str(row.get("factor"))
            value = to_float(row.get("ret") if "ret" in row else row.get("return"))
            if value is None:
                continue
            by_date[trade_date][factor] = value
            factors.add(factor)
        else:
            for factor, raw in row.items():
                if factor in {"trade_date", "as_of", "date"}:
                    continue
                value = to_float(raw)
                if value is None:
                    continue
                by_date[trade_date][str(factor)] = value
                factors.add(str(factor))
    factor_list = sorted(factors)
    dates = [item for item in sorted(by_date) if all(factor in by_date[item] for factor in factor_list)]
    matrix = np.asarray([[by_date[item][factor] for factor in factor_list] for item in dates], dtype=float)
    return dates, factor_list, matrix


def _ewma_variance_vector(matrix: np.ndarray, halflife: int) -> np.ndarray:
    return np.asarray([_ewma_variance(matrix[:, idx].tolist(), halflife) or 0.0 for idx in range(matrix.shape[1])], dtype=float)


def _ewma_covariance_matrix(matrix: np.ndarray, halflife: int) -> np.ndarray:
    weights = _ewma_weights(matrix.shape[0], halflife)
    mean = np.sum(matrix * weights[:, None], axis=0)
    centered = matrix - mean
    return (centered * weights[:, None]).T @ centered


def _newey_west_adjustment(matrix: np.ndarray, halflife: int, lags: int) -> np.ndarray:
    max_lag = min(int(lags), matrix.shape[0] - 1)
    if max_lag <= 0:
        return np.zeros((matrix.shape[1], matrix.shape[1]), dtype=float)
    weights = _ewma_weights(matrix.shape[0], halflife)
    mean = np.sum(matrix * weights[:, None], axis=0)
    centered = matrix - mean
    adjustment = np.zeros((matrix.shape[1], matrix.shape[1]), dtype=float)
    for lag in range(1, max_lag + 1):
        lag_weight = 1.0 - lag / (max_lag + 1.0)
        recent = centered[lag:]
        prior = centered[:-lag]
        pair_weights = weights[lag:]
        pair_weights = pair_weights / pair_weights.sum()
        gamma = (recent * pair_weights[:, None]).T @ prior
        adjustment += lag_weight * (gamma + gamma.T)
    return adjustment


def _correlation_from_covariance(covariance: np.ndarray) -> np.ndarray:
    diag = np.sqrt(np.maximum(np.diag(covariance), 0.0))
    corr = np.eye(covariance.shape[0], dtype=float)
    for i in range(covariance.shape[0]):
        for j in range(i + 1, covariance.shape[1]):
            denom = diag[i] * diag[j]
            value = 0.0 if denom <= 0 else float(covariance[i, j] / denom)
            corr[i, j] = corr[j, i] = max(min(value, 1.0), -1.0)
    return corr


def _project_psd(matrix: np.ndarray) -> tuple[np.ndarray, bool]:
    symmetric = _symmetrize(matrix)
    eigenvalues, eigenvectors = np.linalg.eigh(symmetric)
    clipped = np.clip(eigenvalues, 0.0, None)
    projected = (eigenvectors * clipped) @ eigenvectors.T
    return _symmetrize(projected), bool(np.any(eigenvalues < -1e-12))


def _symmetrize(matrix: np.ndarray) -> np.ndarray:
    return (matrix + matrix.T) / 2.0


def _raise_if_degenerate_covariance(
    *,
    raw_covariance: np.ndarray,
    covariance: np.ndarray,
    factors: list[str],
    observations: int,
) -> None:
    if observations < FACTOR_COVARIANCE_MIN_COMPLETE_OBSERVATIONS:
        raise ValueError(
            "not enough factor return history for covariance: "
            f"complete_observations={observations}, "
            f"min_required={FACTOR_COVARIANCE_MIN_COMPLETE_OBSERVATIONS}, "
            f"factor_count={len(factors)}"
        )
    diagonal = np.diag(covariance)
    if diagonal.size and float(np.min(diagonal)) < FACTOR_COVARIANCE_MIN_DIAGONAL_VARIANCE:
        raw_diagonal = np.diag(_symmetrize(raw_covariance))
        raise ValueError(
            "degenerate factor covariance forecast: "
            f"min_diagonal={float(np.min(diagonal)):.6g}, "
            f"min_required={FACTOR_COVARIANCE_MIN_DIAGONAL_VARIANCE:.6g}, "
            f"raw_min_diagonal={float(np.min(raw_diagonal)):.6g}, "
            f"complete_observations={observations}, "
            f"factor_count={len(factors)}"
        )
    if diagonal.size:
        median_diagonal = float(np.median(diagonal))
        min_diagonal = float(np.min(diagonal))
        if median_diagonal < FACTOR_COVARIANCE_MIN_MEDIAN_DIAGONAL_VARIANCE:
            raw_diagonal = np.diag(_symmetrize(raw_covariance))
            raise ValueError(
                "degenerate factor covariance forecast: "
                f"median_diagonal={median_diagonal:.6g}, "
                f"median_min_required={FACTOR_COVARIANCE_MIN_MEDIAN_DIAGONAL_VARIANCE:.6g}, "
                f"min_diagonal={min_diagonal:.6g}, "
                f"raw_min_diagonal={float(np.min(raw_diagonal)):.6g}, "
                f"complete_observations={observations}, "
                f"factor_count={len(factors)}"
            )
        for block_name, block_indices in _factor_block_indices(factors).items():
            if len(block_indices) < 2:
                continue
            block_diagonal = diagonal[block_indices]
            block_median = float(np.median(block_diagonal))
            block_min_index = int(block_indices[int(np.argmin(block_diagonal))])
            block_min = float(diagonal[block_min_index])
            block_floor = block_median * FACTOR_COVARIANCE_MIN_DIAGONAL_TO_MEDIAN_RATIO
            if block_median > 0 and block_min < block_floor:
                raw_diagonal = np.diag(_symmetrize(raw_covariance))
                raise ValueError(
                    "degenerate factor covariance forecast: "
                    f"min_diagonal={block_min:.6g}, "
                    f"relative_min_required={block_floor:.6g}, "
                    f"block_median_diagonal={block_median:.6g}, "
                    f"block={block_name}, "
                    f"factor={factors[block_min_index]}, "
                    f"global_median_diagonal={median_diagonal:.6g}, "
                    f"ratio_required={FACTOR_COVARIANCE_MIN_DIAGONAL_TO_MEDIAN_RATIO:.6g}, "
                    f"raw_min_diagonal={float(np.min(raw_diagonal)):.6g}, "
                    f"complete_observations={observations}, "
                    f"factor_count={len(factors)}"
                )


def _factor_block_indices(factors: list[str]) -> dict[str, list[int]]:
    blocks: dict[str, list[int]] = defaultdict(list)
    for index, factor in enumerate(factors):
        if factor == "country":
            block = "country"
        elif factor.startswith("style:"):
            block = "style"
        elif factor.startswith("industry:"):
            block = "industry"
        else:
            block = "other"
        blocks[block].append(index)
    return blocks


def _covariance_diagnostics(
    *,
    raw_covariance: np.ndarray,
    covariance: np.ndarray,
    nw_adjustment: np.ndarray,
    factors: list[str],
    dates: list[date],
    variance_halflife: int,
    correlation_halflife: int,
    newey_west_lags: int,
) -> dict[str, Any]:
    eigenvalues = np.linalg.eigvalsh(covariance)
    return {
        "start_date": dates[0].isoformat(),
        "end_date": dates[-1].isoformat(),
        "observations": len(dates),
        "factor_count": len(factors),
        "variance_halflife": variance_halflife,
        "correlation_halflife": correlation_halflife,
        "newey_west_lags": newey_west_lags,
        "is_symmetric": bool(np.allclose(covariance, covariance.T, atol=1e-12)),
        "is_psd": bool(np.min(eigenvalues) >= -1e-12),
        "min_eigenvalue": float(np.min(eigenvalues)),
        "max_eigenvalue": float(np.max(eigenvalues)),
        "frobenius_norm": float(np.linalg.norm(covariance, ord="fro")),
        "raw_min_eigenvalue": float(np.min(np.linalg.eigvalsh(_symmetrize(raw_covariance)))),
        "newey_west_frobenius_norm": float(np.linalg.norm(nw_adjustment, ord="fro")),
    }


def _matrix_dict(matrix: np.ndarray, factors: list[str]) -> dict[str, dict[str, float]]:
    return {
        factor_i: {factor_j: float(matrix[i, j]) for j, factor_j in enumerate(factors)}
        for i, factor_i in enumerate(factors)
    }


def _covariance_rows(matrix: np.ndarray, factors: list[str], trade_date: date) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i, factor_i in enumerate(factors):
        for j, factor_j in enumerate(factors):
            rows.append({"trade_date": trade_date.isoformat(), "factor_i": factor_i, "factor_j": factor_j, "cov": float(matrix[i, j])})
    return rows

