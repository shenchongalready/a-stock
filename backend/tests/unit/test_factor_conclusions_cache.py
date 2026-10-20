"""factor-conclusions 102s fix 差分台 — endpoint reads warm cache instead of recomputing.

Sandbox-provable scope (Codex verifies real-DB latency 102s→sub-second + warm-cache sampling):
- 缓存聚合 == validate_factor summary within 1e-6: the endpoint's 4 effectiveness fields are the
  same aggregation validate_factor does, off ``_round(_,6)`` cached daily values (architect-blessed
  ≤1e-6口径). Bounded-diff pinned on a fixture where rounding bites.
- Endpoint reads the raw ``<factor>`` cache namespace (NOT ``asof_<factor>`` / zoo id) with the
  discriminators (quantiles=5, min_samples=20) the off-peak refresh writes; request path never
  imports/calls validate_factor (no 102s recompute).
- Cold cache degrades: honest ``missing_cache`` marker + null metrics + warning, no fabrication,
  no recompute.
- refresh service runs validate_factor once per default factor with the matching discriminators,
  recording per-factor errors without aborting the batch.
"""
from __future__ import annotations

from statistics import mean

import pytest

from src.services.factor import factor_validation_refresh_service as fvrs
from src.services.factor.factor_parts.primitives import _round
from src.services.factor.factor_validation_identity import (
    CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    canonical_factor_validation_cache_key,
)
from src.services.stock import research_conclusion_service as rcs

pytestmark = pytest.mark.unit


def _cache_row(rank_ic: float, top: float, bottom: float, samples: int = 100) -> dict:
    """A factor_validation_daily_stats row as the store returns it — daily values are ``_round(_,6)``."""
    return {
        "trade_date": None,
        "samples": samples,
        "ic": _round(rank_ic, 6),
        "rank_ic": _round(rank_ic, 6),
        "top_return": _round(top, 6),
        "bottom_return": _round(bottom, 6),
        "spread": _round(top - bottom, 6),
        "query_version": CANONICAL_FACTOR_VALIDATION_QUERY_VERSION,
    }


def test_cache_aggregation_matches_validate_summary_within_1e6():
    # full-precision per-date values (>6 decimals so the cache's _round(_,6) bites)
    series = [
        (0.0123456789, 0.0123456781, 0.0011111119),
        (-0.0234567891, 0.0088888887, 0.0099999991),
        (0.0345678912, 0.0155555553, 0.0022222227),
        (0.0011112223, 0.0066666661, 0.0055555553),
        (-0.0099998887, 0.0044444449, 0.0077777771),
    ]
    rank_ics = [r for r, _, _ in series]
    tops = [t for _, t, _ in series]
    bottoms = [b for _, _, b in series]
    spreads = [t - b for t, b in zip(tops, bottoms)]
    # validate_factor's summary口径: aggregate FULL-precision per-date values, then round
    validate_summary = {
        "mean_rank_ic": _round(mean(rank_ics), 6),
        "positive_rank_ic_ratio": _round(sum(1 for v in rank_ics if v > 0) / len(rank_ics), 4),
        "mean_spread": _round(mean(spreads), 6),
        "top_beats_bottom_ratio": _round(sum(1 for t, b in zip(tops, bottoms) if t > b) / len(tops), 4),
    }
    cache_rows = [_cache_row(r, t, b) for r, t, b in series]
    cache_summary, sample_total = rcs._summary_from_cached_daily(cache_rows)

    # means: bounded by the stored-value rounding (blessed ≤1e-6)
    assert abs(cache_summary["mean_rank_ic"] - validate_summary["mean_rank_ic"]) <= 1e-6
    assert abs(cache_summary["mean_spread"] - validate_summary["mean_spread"]) <= 1e-6
    # ratios over signs/order: rounding daily values doesn't flip them here → exact
    assert cache_summary["positive_rank_ic_ratio"] == validate_summary["positive_rank_ic_ratio"]
    assert cache_summary["top_beats_bottom_ratio"] == validate_summary["top_beats_bottom_ratio"]
    assert sample_total == 500


def test_summary_from_cached_daily_pins_exact():
    rows = [
        {"rank_ic": 0.04, "top_return": 0.03, "bottom_return": 0.01, "spread": 0.02, "samples": 100},
        {"rank_ic": -0.02, "top_return": 0.01, "bottom_return": 0.015, "spread": -0.005, "samples": 80},
        {"rank_ic": 0.06, "top_return": 0.02, "bottom_return": 0.005, "spread": 0.015, "samples": 120},
    ]
    summary, total = rcs._summary_from_cached_daily(rows)
    assert summary["mean_rank_ic"] == _round((0.04 - 0.02 + 0.06) / 3, 6)
    assert summary["positive_rank_ic_ratio"] == _round(2 / 3, 4)  # 2 of 3 rank_ic > 0
    assert summary["mean_spread"] == _round((0.02 - 0.005 + 0.015) / 3, 6)
    assert summary["top_beats_bottom_ratio"] == _round(2 / 3, 4)  # top>bottom in rows 1 & 3
    assert total == 300


def test_endpoint_reads_raw_cache_namespace_no_recompute(monkeypatch):
    captured: dict = {}

    class _FakeStore:
        def list_factor_validation_daily_stats(self, *, factor, horizon_days, window_days,
                                               quantiles, min_samples_per_date, **_kw):
            captured.update(
                factor=factor, horizon_days=horizon_days, window_days=window_days,
                quantiles=quantiles, min_samples_per_date=min_samples_per_date,
            )
            return [_cache_row(0.05, 0.02, 0.01, samples=120) for _ in range(30)]

    monkeypatch.setattr(rcs, "_STORE", _FakeStore())
    out = rcs.factor_research_conclusions(factors=["pe_ttm"], horizon_days=20, window_days=365)

    # canonical neutralized namespace, discriminators == the off-peak refresh
    assert captured == {
        "factor": canonical_factor_validation_cache_key("pe_ttm"), "horizon_days": 20, "window_days": 365,
        "quantiles": 5, "min_samples_per_date": 20,
    }
    row = out["items"][0]
    assert row["data_status"] == "ok"
    assert row["query_version"] == CANONICAL_FACTOR_VALIDATION_QUERY_VERSION
    assert row["query_mode"] == "cached_daily_stats"
    assert row["coverage"]["samples_basis"] == "sum_of_daily_samples"  # honest provenance
    assert row["dates"] == 30 and row["samples"] == 30 * 120
    for field in ("mean_rank_ic", "positive_rank_ic_ratio", "mean_spread", "top_beats_bottom_ratio"):
        assert row[field] is not None
    # request path must NOT pull validate_factor into scope (no 102s recompute)
    assert not hasattr(rcs, "validate_factor")


def test_cold_cache_degrades_no_fabrication(monkeypatch):
    class _EmptyStore:
        def list_factor_validation_daily_stats(self, **_kw):
            return []

    monkeypatch.setattr(rcs, "_STORE", _EmptyStore())
    out = rcs.factor_research_conclusions(factors=["pe_ttm", "pb"])

    assert out["missing_factors"] == ["pe_ttm", "pb"]
    for row in out["items"]:
        assert row["data_status"] == "missing_cache"
        assert row["effectiveness"] == "数据缺失"
        # no fabrication: metrics are null, not invented
        assert row["mean_rank_ic"] is None and row["mean_spread"] is None
        assert row["samples"] is None and row["dates"] == 0
        assert "验证缓存未就绪" in row["warning"]
    assert out["strong_factors"] == [] and out["weak_factors"] == []
    assert not hasattr(rcs, "validate_factor")  # never recomputes on miss


def test_refresh_calls_validate_factor_per_default_factor(monkeypatch):
    calls: list = []

    def fake_validate(*, factor, horizon_days, window_days, sample_limit, min_samples_per_date, statement_timeout):
        calls.append((factor, horizon_days, window_days, sample_limit, min_samples_per_date, statement_timeout))
        return {"dates": 250}

    monkeypatch.setattr(fvrs, "validate_factor", fake_validate)
    out = fvrs.refresh_factor_validation_cache()

    assert [c[0] for c in calls] == list(rcs.DEFAULT_FACTORS)
    # discriminators MUST match the endpoint cache read; the off-peak refresh passes a long timeout
    for _factor, horizon, window, sample_limit, min_samples, statement_timeout in calls:
        assert (horizon, window, sample_limit, min_samples) == (20, 365, 80000, 20)
        assert statement_timeout == "60s"  # request path keeps 20s; refresh runs to completion (Codex-tuned)
    assert out["refreshed"] == {factor: 250 for factor in rcs.DEFAULT_FACTORS}
    assert out["errors"] == []


def test_refresh_records_per_factor_error_and_continues(monkeypatch):
    def fake_validate(*, factor, **_kw):
        if factor == "pb":
            raise RuntimeError("boom")
        return {"dates": 100}

    monkeypatch.setattr(fvrs, "validate_factor", fake_validate)
    out = fvrs.refresh_factor_validation_cache(factors=["pe_ttm", "pb", "momentum_20d"])

    assert out["refreshed"] == {"pe_ttm": 100, "momentum_20d": 100}
    assert out["errors"] == [{"factor": "pb", "error": "boom"}]
