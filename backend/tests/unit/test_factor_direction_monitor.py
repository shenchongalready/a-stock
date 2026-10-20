from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pytest

from src.quant.risk_model.direction_monitor import DirectionWindow, factor_direction_report


pytestmark = pytest.mark.unit


def test_fd1_direction_monitor_golden_metrics_and_pit_cutoff() -> None:
    dates = [date(2026, 1, 1) + timedelta(days=idx) for idx in range(6)]
    returns = [0.01, -0.02, 0.03, 0.04, -0.01, 9.99]
    rows = [{"trade_date": day, "factor": "style:size", "ret": ret} for day, ret in zip(dates, returns, strict=True)]
    rows += [{"trade_date": dates[0], "factor": "style:beta", "ret": 0.02}]

    result = factor_direction_report(
        rows,
        as_of=dates[4],
        style_factors=("size", "beta"),
        windows=(DirectionWindow("last3", 3), DirectionWindow("full", None)),
        min_observations=2,
        top_n=2,
        trading_days_per_year=252,
    )

    full = result["factors"]["size"]["windows"]["full"]
    values = np.asarray([0.01, -0.02, 0.03, 0.04, -0.01], dtype=float)
    mean = float(np.mean(values))
    std = float(np.std(values, ddof=1))
    assert result["as_of"] == "2026-01-05"
    assert result["pit"] == "uses persisted factor_returns with trade_date <= as_of"
    assert full["status"] == "ok"
    assert full["observation_count"] == 5
    assert full["cumulative_return"] == pytest.approx(float(np.sum(values)))
    assert full["compounded_cumulative_return"] == pytest.approx(float(np.prod(1.0 + values) - 1.0))
    assert full["daily_mean"] == pytest.approx(mean)
    assert full["annualized_return"] == pytest.approx(mean * 252)
    assert full["t_stat"] == pytest.approx(mean / (std / math.sqrt(5)))
    assert full["ir"] == pytest.approx((mean / std) * math.sqrt(252))
    assert full["positive_day_ratio"] == pytest.approx(3 / 5)
    assert full["top_n_positive_contribution_ratio"] == pytest.approx((0.04 + 0.03) / (0.01 + 0.03 + 0.04))
    assert full["top_n"] == 2

    last3 = result["factors"]["size"]["windows"]["last3"]
    last3_values = np.asarray([0.03, 0.04, -0.01], dtype=float)
    assert last3["observation_count"] == 3
    assert last3["start_date"] == "2026-01-03"
    assert last3["end_date"] == "2026-01-05"
    assert last3["cumulative_return"] == pytest.approx(float(np.sum(last3_values)))
    assert last3["compounded_cumulative_return"] == pytest.approx(float(np.prod(1.0 + last3_values) - 1.0))

    assert result["factors"]["beta"]["windows"]["full"]["status"] == "insufficient"
    assert result["factors"]["beta"]["windows"]["full"]["reason"] == "insufficient_observations"


def test_fd1_direction_monitor_marks_empty_factor_missing() -> None:
    result = factor_direction_report(
        [{"trade_date": date(2026, 1, 1), "factor": "style:size", "ret": 0.01}],
        as_of=date(2026, 1, 1),
        style_factors=("momentum",),
        windows=(DirectionWindow("full", None),),
        min_observations=2,
    )

    assert result["status"] == "ok"
    assert result["factors"]["momentum"]["status"] == "missing"
    assert result["factors"]["momentum"]["windows"]["full"]["status"] == "insufficient"
    assert result["factors"]["momentum"]["windows"]["full"]["observation_count"] == 0


def test_fd1_direction_monitor_rejects_invalid_config() -> None:
    with pytest.raises(ValueError, match="min_observations"):
        factor_direction_report([], min_observations=0)
    with pytest.raises(ValueError, match="top_n"):
        factor_direction_report([], top_n=0)
    with pytest.raises(ValueError, match="trading_days_per_year"):
        factor_direction_report([], trading_days_per_year=0)
