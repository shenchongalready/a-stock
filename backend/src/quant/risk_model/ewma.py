from __future__ import annotations

import numpy as np


def ewma_variance(values: list[float], halflife: int) -> float | None:
    if len(values) < 2:
        return None
    arr = np.asarray(values, dtype=float)
    weights = ewma_weights(len(arr), halflife)
    mean = float(np.sum(arr * weights))
    variance = float(np.sum(weights * (arr - mean) ** 2))
    return max(variance, 0.0)


def ewma_weights(length: int, halflife: int) -> np.ndarray:
    if length <= 0:
        return np.asarray([], dtype=float)
    decay = 0.5 ** (1.0 / max(float(halflife), 1.0))
    # oldest -> newest, newest has the largest weight
    powers = np.arange(length - 1, -1, -1, dtype=float)
    weights = decay**powers
    return weights / weights.sum()
