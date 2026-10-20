"""统计原语（rank/pearson/zscore/icir…，GFS-R3 拆分，逐字搬自 factor_service）。验证链用。"""
from __future__ import annotations

from src.services.factor.factor_parts.common import *  # noqa: F401,F403

def _rank(values: list[float]) -> list[float]:
    ordered = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        avg_rank = (i + j + 2) / 2
        for k in range(i, j + 1):
            ranks[ordered[k][0]] = avg_rank
        i = j + 1
    return ranks


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mx = mean(xs)
    my = mean(ys)
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return cov / math.sqrt(vx * vy)


def _percentile(values: list[float], pct: float) -> float | None:
    clean = sorted(v for v in values if math.isfinite(v))
    if not clean:
        return None
    if len(clean) == 1:
        return clean[0]
    pos = (len(clean) - 1) * pct
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return clean[int(pos)]
    weight = pos - lo
    return clean[lo] * (1 - weight) + clean[hi] * weight


def _zscore(values: list[float]) -> list[float] | None:
    if len(values) < 2:
        return None
    avg = mean(values)
    var = sum((value - avg) ** 2 for value in values) / len(values)
    if var <= 0:
        return None
    std = math.sqrt(var)
    return [(value - avg) / std for value in values]


def _winsorized_zscores(values: list[float]) -> list[float] | None:
    if len(values) < 2:
        return None
    low = _percentile(values, 0.01)
    high = _percentile(values, 0.99)
    if low is None or high is None:
        return None
    clipped = [min(max(value, low), high) for value in values]
    return _zscore(clipped)


def _market_cap_bucket(total_mv: float, cutoffs: list[float]) -> int:
    for index, cutoff in enumerate(cutoffs, start=1):
        if total_mv <= cutoff:
            return index
    return len(cutoffs) + 1


def _icir(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    avg = mean(values)
    var = sum((value - avg) ** 2 for value in values) / (len(values) - 1)
    if var <= 0:
        return None
    return avg / math.sqrt(var)


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    avg = mean(values)
    var = sum((value - avg) ** 2 for value in values) / (len(values) - 1)
    if var <= 0:
        return None
    return avg / (math.sqrt(var) / math.sqrt(len(values)))


def _rank_ic_half_life(values: list[float]) -> float | None:
    if len(values) < 3:
        return None
    xs = values[:-1]
    ys = values[1:]
    rho = _pearson(xs, ys)
    if rho is None or rho <= 0 or rho >= 1:
        return None
    return math.log(0.5) / math.log(rho)



__all__ = [
    "_rank", "_pearson", "_percentile", "_zscore", "_winsorized_zscores",
    "_market_cap_bucket", "_icir", "_t_stat", "_rank_ic_half_life",
]
