from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.quant.factors import evaluate_factor, list_factors
from src.quant.factors.base import decay_linear, ts_argmax, ts_argmin, ts_rank


pytestmark = pytest.mark.unit


def _panel() -> dict[str, pd.DataFrame]:
    index = pd.date_range("2024-01-01", periods=90, freq="D")
    cols = ["000001.SZ", "000002.SZ", "000003.SZ", "000004.SZ"]
    base = np.arange(len(index) * len(cols), dtype=float).reshape(len(index), len(cols))
    close = pd.DataFrame(base / 10.0 + 10.0, index=index, columns=cols)
    close.iloc[5, 1] = np.nan
    close.iloc[20:23, 2] = 12.0
    open_ = close + 0.1
    high = close + 0.5
    low = close - 0.5
    volume = pd.DataFrame((base % 17) * 100 + 1000, index=index, columns=cols)
    amount = volume * close
    return {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "amount": amount,
        "vwap": close,
        "returns": close.pct_change(),
    }


def _old_ts_rank(df: pd.DataFrame, n: int) -> pd.DataFrame:
    def _last_rank(arr: np.ndarray) -> float:
        if np.isnan(arr).all():
            return np.nan
        last = arr[-1]
        if np.isnan(last):
            return np.nan
        valid = arr[~np.isnan(arr)]
        if valid.size == 0:
            return np.nan
        less = (valid < last).sum()
        eq = (valid == last).sum()
        rank_avg = less + 0.5 * (eq + 1)
        return float(rank_avg / valid.size)

    return df.rolling(window=n, min_periods=n).apply(_last_rank, raw=True)


def _old_ts_argmax(df: pd.DataFrame, n: int) -> pd.DataFrame:
    def _argmax(arr: np.ndarray) -> float:
        if np.isnan(arr).all():
            return np.nan
        return float(np.argmax(np.where(np.isnan(arr), -np.inf, arr)))

    return df.rolling(window=n, min_periods=n).apply(_argmax, raw=True)


def _old_ts_argmin(df: pd.DataFrame, n: int) -> pd.DataFrame:
    def _argmin(arr: np.ndarray) -> float:
        if np.isnan(arr).all():
            return np.nan
        return float(np.argmin(np.where(np.isnan(arr), np.inf, arr)))

    return df.rolling(window=n, min_periods=n).apply(_argmin, raw=True)


def _old_decay_linear(df: pd.DataFrame, n: int) -> pd.DataFrame:
    weights = np.arange(n, 0, -1, dtype=np.float64)
    weights /= weights.sum()

    def _apply(arr: np.ndarray) -> float:
        if np.isnan(arr).any():
            return np.nan
        return float(np.dot(arr, weights))

    return df.rolling(window=n, min_periods=n).apply(_apply, raw=True)


@pytest.mark.parametrize(
    ("new_func", "old_func", "window"),
    [
        (ts_rank, _old_ts_rank, 5),
        (ts_argmax, _old_ts_argmax, 5),
        (ts_argmin, _old_ts_argmin, 5),
        (decay_linear, _old_decay_linear, 5),
    ],
)
def test_vectorized_time_series_operators_match_legacy_edges(new_func, old_func, window: int) -> None:
    df = pd.DataFrame(
        {
            "tie": [1.0, 2.0, 2.0, 4.0, 2.0, 5.0, 6.0],
            "nan": [1.0, 2.0, np.nan, 4.0, 5.0, 6.0, 7.0],
            "constant": [3.0] * 7,
        },
        index=pd.date_range("2024-01-01", periods=7),
    )

    result = new_func(df, window)
    expected = old_func(df, window)

    np.testing.assert_allclose(result.to_numpy(), expected.to_numpy(), rtol=0, atol=1e-12, equal_nan=True)
    assert result.index.equals(expected.index)
    assert result.columns.equals(expected.columns)


def test_vectorized_operators_keep_min_periods_guard() -> None:
    df = pd.DataFrame({"x": [1.0, 2.0, 3.0]})

    with pytest.raises(ValueError):
        ts_rank(df, 3, min_periods=2)
    with pytest.raises(ValueError):
        ts_argmax(df, 3, min_periods=2)
    with pytest.raises(ValueError):
        ts_argmin(df, 3, min_periods=2)


def test_all_registered_factors_match_after_operator_vectorization_on_small_panel() -> None:
    panel = _panel()
    for definition in list_factors(guard_status="pass"):
        result = evaluate_factor(definition, panel)
        assert result.index.equals(panel["close"].index)
        assert result.columns.equals(panel["close"].columns)
        assert not np.isinf(result.to_numpy(dtype=float, na_value=np.nan)).any(), definition.id
