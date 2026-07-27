"""PA-5-4 _factor_effectiveness batch-prefetch equivalence (pure unit, no DB).

The report hot path used to issue N factors x W windows serial cache reads. It now does
one batched read (`list_factor_validation_daily_stats_batch`) and feeds each cell via
`prefetched_rows`. These tests mock `_STORE` so the batched-and-grouped path and the
old per-call path see the SAME data, and assert byte-identical results cell by cell.
"""
from __future__ import annotations

from datetime import date

import pytest

import src.services.factor.factor_history_summary_service as svc


pytestmark = pytest.mark.unit

K = svc._cache_key  # factor_name -> "asof_<factor>"
FACTORS = ["composite_score_pit4", "valuation"]
WINDOWS = [365, 1095]
KW = dict(horizon_days=20, quantiles=5, min_samples_per_date=50)


def _row(d: str, ic: float, rank_ic: float, top: float, bottom: float, samples: int = 100) -> dict:
    return {
        "trade_date": d,
        "samples": samples,
        "ic": ic,
        "rank_ic": rank_ic,
        "top_return": top,
        "bottom_return": bottom,
        "spread": top - bottom,
        "generated_at": "2026-06-25T00:00:00",
        "data_latest_date": "2026-06-20",
    }


# dataset keyed by (cache_key, window_days); (valuation, 1095) intentionally absent -> cache miss
DATASET = {
    (K("composite_score_pit4"), 365): [_row("2026-06-18", 0.05, 0.04, 0.02, -0.01), _row("2026-06-19", 0.06, 0.05, 0.03, -0.02)],
    (K("composite_score_pit4"), 1095): [_row("2026-06-17", 0.01, 0.0, 0.01, 0.0)],
    (K("valuation"), 365): [_row("2026-06-18", -0.03, -0.02, -0.01, 0.02)],
}


def _fake_single(*, factor, horizon_days, window_days, quantiles, min_samples_per_date, data_latest_date=None):
    return [dict(r) for r in DATASET.get((factor, window_days), [])]


def _fake_batch(*, factors, horizon_days, windows, quantiles, min_samples_per_date, data_latest_date=None):
    out = []
    for f in factors:
        for w in windows:  # real SQL orders by factor, window_days, trade_date — same grouping order
            for r in DATASET.get((f, w), []):
                out.append({"factor": f, "window_days": w, **dict(r)})
    return out


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(svc._STORE, "list_factor_validation_daily_stats", _fake_single)
    monkeypatch.setattr(svc._STORE, "list_factor_validation_daily_stats_batch", _fake_batch)


def _eff(factor, window, *, prefetched, force_refresh=False, compute_on_miss=False):
    return svc._factor_effectiveness(
        factor_name=factor, window_days=window, force_refresh=force_refresh,
        compute_on_miss=compute_on_miss, prefetched_rows=prefetched, **KW,
    )


def test_prefetch_grouping_is_byte_identical_to_per_call(patched) -> None:
    grouped = svc._prefetch_effectiveness_rows(factors=FACTORS, windows=WINDOWS, **KW)
    for f in FACTORS:
        for w in WINDOWS:
            single = _fake_single(factor=K(f), window_days=w, **KW)
            got = grouped.get((K(f), w), [])
            assert got == single  # same rows, same 9-key shape (factor/window_days stripped)
            for r in got:
                assert "factor" not in r and "window_days" not in r


def test_factor_effectiveness_batch_equals_per_call_cell_by_cell(patched) -> None:
    grouped = svc._prefetch_effectiveness_rows(factors=FACTORS, windows=WINDOWS, **KW)
    for f in FACTORS:
        for w in WINDOWS:
            batch = _eff(f, w, prefetched=grouped.get((K(f), w), []))
            per_call = _eff(f, w, prefetched=None)
            assert batch == per_call  # byte-identical summary (avg_ic, conclusion, cache_hit, ...)


def test_cache_hit_flag_and_counts(patched) -> None:
    grouped = svc._prefetch_effectiveness_rows(factors=FACTORS, windows=WINDOWS, **KW)
    hit = _eff("composite_score_pit4", 365, prefetched=grouped[(K("composite_score_pit4"), 365)])
    assert hit["cache_hit"] is True and hit["day_count"] == 2
    miss = _eff("valuation", 1095, prefetched=grouped.get((K("valuation"), 1095), []))  # absent -> []
    assert miss["cache_hit"] is False and miss["day_count"] == 0
    assert miss == _eff("valuation", 1095, prefetched=None)  # miss cell identical to per-call miss


def test_force_refresh_is_parse_only_and_reads_prefetched_snapshot(patched) -> None:
    bogus = [_row("2099-01-01", 9.9, 9.9, 9.9, 0.0)]
    with_pref = _eff("composite_score_pit4", 365, prefetched=bogus, force_refresh=True)
    without = _eff("composite_score_pit4", 365, prefetched=None, force_refresh=True)
    assert with_pref["avg_spread"] == 9.9
    assert without["avg_spread"] == 0.04


def test_report_path_collapses_n_reads_to_one_batch(monkeypatch) -> None:
    calls = {"single": 0, "batch": 0}

    def _count_single(**kw):
        calls["single"] += 1
        return _fake_single(**kw)

    def _count_batch(**kw):
        calls["batch"] += 1
        return _fake_batch(**kw)

    monkeypatch.setattr(svc._STORE, "list_factor_validation_daily_stats", _count_single)
    monkeypatch.setattr(svc._STORE, "list_factor_validation_daily_stats_batch", _count_batch)
    monkeypatch.setattr(svc, "_latest_factor_date", lambda *a, **k: date(2026, 6, 20))
    monkeypatch.setattr(
        svc, "_current_factor_rows",
        lambda *a, **k: [{"factor_name": f, "factor_value": 1.0, "factor_date": date(2026, 6, 20), "metadata": {}} for f in FACTORS],
    )
    monkeypatch.setattr(svc, "_market_percentiles", lambda **k: {})
    monkeypatch.setattr(svc, "_own_history_stats", lambda **k: {})

    out = svc.get_factor_history_summary(
        ts_code="000001.SZ", factors=FACTORS, windows=tuple(WINDOWS), compute_effectiveness_on_miss=False,
    )
    assert calls["batch"] == 1  # one batched read for all factors x windows
    assert calls["single"] == 0  # zero per-call reads on the report path
    assert out["factor_count"] == len(FACTORS)


def test_force_refresh_still_uses_single_readonly_prefetch(monkeypatch) -> None:
    calls = {"batch": 0}
    monkeypatch.setattr(svc._STORE, "list_factor_validation_daily_stats", _fake_single)
    monkeypatch.setattr(
        svc._STORE, "list_factor_validation_daily_stats_batch",
        lambda **kw: calls.__setitem__("batch", calls["batch"] + 1) or _fake_batch(**kw),
    )
    monkeypatch.setattr(svc, "_latest_factor_date", lambda *a, **k: date(2026, 6, 20))
    monkeypatch.setattr(
        svc, "_current_factor_rows",
        lambda *a, **k: [{"factor_name": f, "factor_value": 1.0, "factor_date": date(2026, 6, 20), "metadata": {}} for f in FACTORS],
    )
    monkeypatch.setattr(svc, "_market_percentiles", lambda **k: {})
    monkeypatch.setattr(svc, "_own_history_stats", lambda **k: {})

    # Compatibility-only flag: GET still performs exactly one materialized cache read.
    svc.get_factor_history_summary(
        ts_code="000001.SZ", factors=FACTORS, windows=tuple(WINDOWS), force_refresh=True, compute_effectiveness_on_miss=False,
    )
    assert calls["batch"] == 1
