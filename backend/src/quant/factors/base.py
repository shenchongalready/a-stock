"""Alpha Zoo base operators.

Operators all act on **wide** ``pd.DataFrame`` where ``index = trading_date``
(DatetimeIndex) and ``columns = instrument_code`` (str). The factor compute
contract returns a DataFrame of the same shape — raw scores, NaN preserved
in warmup / missing data; +/- inf is forbidden (registry rejects it).

NaN policy: every operator propagates NaN; no silent ``fillna(0)``. A constant
window for ``ts_corr`` / ``ts_cov`` returns NaN, not zero.

Lookahead ban: ``delta(df, d)`` requires ``d >= 1``; the negative-shift
``Ref(df, -n)`` form is intentionally absent.
"""

from __future__ import annotations

import logging
from enum import Enum

import numpy as np
import pandas as pd

from src.utils.market_units import amount_to_yuan, vol_to_shares


logger = logging.getLogger(__name__)


class Market(str, Enum):
    """Market identifier used by ``vwap`` for market-specific formulas."""

    EQUITY_US = "equity_us"
    EQUITY_CN = "equity_cn"
    EQUITY_HK = "equity_hk"
    CRYPTO = "crypto"
    FUTURES = "futures"


def _as_float(df: pd.DataFrame) -> pd.DataFrame:
    if df.dtypes.eq(np.float64).all():
        return df
    return df.astype(np.float64)


def _ensure_window(name: str, n: int, *, min_periods: int | None = None, minimum: int = 1) -> tuple[int, int]:
    window = int(n)
    if window < minimum:
        raise ValueError(f"{name} window must be >= {minimum}, got {n}")
    periods = window if min_periods is None else int(min_periods)
    if periods < window:
        raise ValueError("ts_* min_periods must be >= window (lookahead/warmup guard)")
    return window, periods


def rank(df: pd.DataFrame) -> pd.DataFrame:
    """Cross-sectional percentile rank per row (axis=1, ties=average, pct=True).

    NaN inputs stay NaN. An all-NaN row returns an all-NaN row.
    """
    return df.rank(axis=1, method="average", pct=True, na_option="keep")


def scale(df: pd.DataFrame, a: float = 1.0) -> pd.DataFrame:
    """Per-row L1 normalize so sum of absolute values equals ``a``.

    Rows whose abs-sum is 0 (or all-NaN) become NaN — never silent zero.
    """
    df = _as_float(df)
    abs_sum = df.abs().sum(axis=1, skipna=True)
    abs_sum = abs_sum.where(abs_sum > 0)  # zero → NaN
    return df.mul(a).div(abs_sum, axis=0)


def ts_rank(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling rank (last value's rank within the n-window), per column.

    Warmup (first ``n-1`` rows per column) returns NaN. Result is a percentile
    in [0, 1] so it is compositionally compatible with cross-sectional rank.
    """
    window, periods = _ensure_window("ts_rank", n, min_periods=min_periods)

    return _as_float(df).rolling(window=window, min_periods=periods).rank(method="average", pct=True)


def ts_corr(x: pd.DataFrame, y: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling Pearson correlation per column, min_periods=n.

    Constant series in the window → NaN (no silent zero). Pairs are inner-joined
    on columns; columns missing from either side become NaN.
    """
    window, periods = _ensure_window("ts_corr", n, min_periods=min_periods, minimum=2)
    x = _as_float(x)
    y = _as_float(y)
    cols = x.columns.union(y.columns)
    xa = x.reindex(columns=cols)
    ya = y.reindex(columns=cols)
    corr = xa.rolling(window=window, min_periods=periods).corr(ya)
    # corr above can produce +/- inf when one series is constant in some
    # pandas versions; force to NaN.
    return corr.replace([np.inf, -np.inf], np.nan)


def ts_cov(x: pd.DataFrame, y: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling sample covariance per column, min_periods=n."""
    window, periods = _ensure_window("ts_cov", n, min_periods=min_periods, minimum=2)
    x = _as_float(x)
    y = _as_float(y)
    cols = x.columns.union(y.columns)
    xa = x.reindex(columns=cols)
    ya = y.reindex(columns=cols)
    cov = xa.rolling(window=window, min_periods=periods).cov(ya)
    return cov.replace([np.inf, -np.inf], np.nan)


def ts_mean(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling mean per column, warmup → NaN."""
    window, periods = _ensure_window("ts_mean", n, min_periods=min_periods)
    return df.rolling(window=window, min_periods=periods).mean()


def ts_std(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling sample std (ddof=1) per column, warmup → NaN."""
    window, periods = _ensure_window("ts_std", n, min_periods=min_periods, minimum=2)
    return df.rolling(window=window, min_periods=periods).std(ddof=1)


def ts_max(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling max per column, warmup → NaN."""
    window, periods = _ensure_window("ts_max", n, min_periods=min_periods)
    return df.rolling(window=window, min_periods=periods).max()


def ts_min(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling min per column, warmup → NaN."""
    window, periods = _ensure_window("ts_min", n, min_periods=min_periods)
    return df.rolling(window=window, min_periods=periods).min()


def _argmax_last(arr: np.ndarray) -> float:
    if np.isnan(arr).all():
        return np.nan
    arr_filled = np.where(np.isnan(arr), -np.inf, arr)
    return float(np.argmax(arr_filled))


def _argmin_last(arr: np.ndarray) -> float:
    if np.isnan(arr).all():
        return np.nan
    arr_filled = np.where(np.isnan(arr), np.inf, arr)
    return float(np.argmin(arr_filled))


def ts_argmax(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling argmax (0-based index into the window), warmup → NaN."""
    window, periods = _ensure_window("ts_argmax", n, min_periods=min_periods)
    if periods != window:
        return df.rolling(window=window, min_periods=periods).apply(_argmax_last, raw=True)
    return _rolling_arg(df, window=window, kind="max")


def ts_argmin(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling argmin (0-based index into the window), warmup → NaN."""
    window, periods = _ensure_window("ts_argmin", n, min_periods=min_periods)
    if periods != window:
        return df.rolling(window=window, min_periods=periods).apply(_argmin_last, raw=True)
    return _rolling_arg(df, window=window, kind="min")


def delta(df: pd.DataFrame, d: int) -> pd.DataFrame:
    """First difference at lag ``d``: ``df - df.shift(d)``.

    Lookahead ban: ``d >= 1`` strictly. Negative lag forbidden.
    """
    if d < 1:
        raise ValueError(f"delta lag must be >= 1 (lookahead ban), got {d}")
    return df - df.shift(d)


def delay(df: pd.DataFrame, d: int) -> pd.DataFrame:
    """Lagged value at ``d`` bars; ``d >= 1`` keeps the lookahead ban intact."""
    if d < 1:
        raise ValueError(f"delta lag must be >= 1 (lookahead ban), got {d}")
    return df.shift(d)


def ts_sum(df: pd.DataFrame, n: int, min_periods: int | None = None) -> pd.DataFrame:
    """Rolling sum per column, warmup -> NaN."""
    window, periods = _ensure_window("ts_sum", n, min_periods=min_periods)
    return df.rolling(window=window, min_periods=periods).sum()


def decay_linear(df: pd.DataFrame, n: int) -> pd.DataFrame:
    """Linear decay-weighted moving average, weights ``n, n-1, ..., 1`` normalized.

    Warmup (first ``n-1`` rows) → NaN.
    """
    if n < 1:
        raise ValueError(f"decay_linear window must be >= 1, got {n}")
    weights = np.arange(n, 0, -1, dtype=np.float64)
    weights /= weights.sum()

    values = _as_float(df)
    out = sum(float(weight) * values.shift(offset) for offset, weight in enumerate(reversed(weights)))
    valid_count = values.rolling(window=n, min_periods=n).count()
    return out.where(valid_count == n)


def _rolling_arg(df: pd.DataFrame, *, window: int, kind: str) -> pd.DataFrame:
    values = _as_float(df)
    arr = values.to_numpy(dtype=np.float64, copy=False)
    out = np.full(arr.shape, np.nan, dtype=np.float64)
    if arr.shape[0] < window:
        return pd.DataFrame(out, index=values.index, columns=values.columns)
    windows = np.lib.stride_tricks.sliding_window_view(arr, window_shape=window, axis=0)
    valid = ~np.isnan(windows).any(axis=2)
    if kind == "max":
        arg = np.argmax(windows, axis=2).astype(np.float64)
    elif kind == "min":
        arg = np.argmin(windows, axis=2).astype(np.float64)
    else:
        raise ValueError(f"unsupported rolling arg kind: {kind}")
    arg[~valid] = np.nan
    out[window - 1 :, :] = arg
    return pd.DataFrame(out, index=values.index, columns=values.columns)


def signed_power(df: pd.DataFrame, p: float) -> pd.DataFrame:
    """``sign(df) * |df|**p`` — preserves sign; never produces complex output."""
    arr = df.to_numpy(dtype=np.float64, na_value=np.nan)
    out = np.sign(arr) * np.power(np.abs(arr), p)
    return pd.DataFrame(out, index=df.index, columns=df.columns)


def safe_div(a: pd.DataFrame, b: pd.DataFrame, eps: float = 1e-12) -> pd.DataFrame:
    """Safe division: ``a / (b + eps * sign(b))``.

    Where ``b == 0`` exactly (or NaN), result is NaN — never silently inf or 0.
    """
    a = _as_float(a)
    b = _as_float(b)
    sign = np.sign(b.to_numpy(dtype=np.float64, na_value=np.nan))
    # b == 0 → sign == 0 → denom == 0 → NaN below
    denom_arr = b.to_numpy(dtype=np.float64, na_value=np.nan) + eps * sign
    denom = pd.DataFrame(denom_arr, index=b.index, columns=b.columns)
    result = a.div(denom)
    return result.replace([np.inf, -np.inf], np.nan)


def vwap(panel: dict[str, pd.DataFrame], market: Market | str) -> pd.DataFrame:
    """Market-aware VWAP-equivalent reference price.

    - ``equity_cn``: ``amount(CNY) / volume(shares)`` — Tushare's
      ``daily.amount`` is in **千元 (thousand CNY)** and ``daily.vol`` is in
      **手 (100 shares)**. The canonical conversion lives in ``market_units``.
      A supplied ``panel['vwap']`` is compared with the amount/volume-derived
      magnitude; a scale mismatch is recomputed instead of passing through.
    - ``equity_us`` / ``equity_hk`` / ``futures``: typical price ``(H + L + C + O) / 4``
      when ``panel["vwap"]`` is absent.
    - ``crypto``: prefer ``panel["vwap"]`` if provided, else typical price.

    Any missing required column → NaN propagation; never silent zero.
    """
    if isinstance(market, str):
        market = Market(market)

    if market is Market.EQUITY_CN:
        if "amount" not in panel or "volume" not in panel:
            raise KeyError("vwap(equity_cn) requires panel['amount'] and panel['volume']")
        expected = safe_div(
            amount_to_yuan(panel["amount"], market="equity_cn"),
            vol_to_shares(panel["volume"], market="equity_cn"),
        )
        adjustment_ratio = panel.get("vwap_adjustment_ratio")
        if adjustment_ratio is not None and not adjustment_ratio.empty:
            expected = expected * adjustment_ratio
        if "vwap" not in panel:
            return expected
        supplied = _as_float(panel["vwap"])
        overlap = supplied.notna() & expected.notna() & expected.ne(0)
        ratios = supplied.abs().where(overlap).div(expected.abs().where(overlap)).stack()
        finite = ratios[np.isfinite(ratios.to_numpy(dtype=float, na_value=np.nan))]
        if not finite.empty:
            median_ratio = float(finite.median())
            if median_ratio < 0.5 or median_ratio > 2.0:
                logger.warning(
                    "equity_cn VWAP scale mismatch; recomputing from canonical amount/volume units",
                    extra={"median_supplied_to_expected_ratio": median_ratio},
                )
                return expected
        return supplied.where(supplied.notna(), expected)

    if "vwap" in panel:
        return panel["vwap"]

    required = ("open", "high", "low", "close")
    missing = [k for k in required if k not in panel]
    if missing:
        raise KeyError(f"vwap({market.value}) requires panel keys {required}; missing {missing}")
    return (panel["open"] + panel["high"] + panel["low"] + panel["close"]) / 4.0


FUNCTIONS = {
    "rank": rank,
    "scale": scale,
    "signed_power": signed_power,
    "delta": delta,
    "delay": delay,
    "ts_delta": delta,
    "ts_sum": ts_sum,
    "ts_mean": ts_mean,
    "ts_std": ts_std,
    "ts_min": ts_min,
    "ts_max": ts_max,
    "ts_rank": ts_rank,
    "ts_corr": ts_corr,
    "ts_cov": ts_cov,
    "ts_argmax": ts_argmax,
    "ts_argmin": ts_argmin,
    "decay_linear": decay_linear,
    "safe_div": safe_div,
}
