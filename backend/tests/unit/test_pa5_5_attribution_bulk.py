"""PA-5-5 build_attribution_report range-batch equivalence (pure unit, no DB).

The production `build_attribution_report` now loads all per-day inputs once via
`_AttributionBatchContext` (replacing ~9 reads/day). This test embeds a VERBATIM copy of
the pre-PA-5-5 per-day implementation and runs both against one `_FakeRepo` that serves the
per-day reads (as_of/for_date) and the batched reads (*_between, *_dates/*_for_dates,
constituents_between) from the SAME data. It asserts the whole report dict is byte-identical.

Coverage (the equivalence命门 the architect flagged):
  * cross-day as-of reuse — factor_covariance dated BEFORE the range, reused for every day;
  * target=None — no specific_risk rows at all → as-of empty for every day;
  * benchmark across a rebalance — constituents differ between consecutive exposure dates;
  * non-adjacent first prev — return_dates[0]'s previous_trade_date is a "Friday", not start-1;
  * a computed period AND a missing branch (missing_factor_returns_or_universe).
"""
from __future__ import annotations

import copy
import json
from datetime import date
from typing import Any

import pytest

import src.quant.attribution.pit as pit
from src.quant.attribution.linking import link_attribution_periods
from src.quant.attribution.single_period import single_period_attribution
from src.quant.portfolio_optimizer.pit_inputs import normalize_constituent_weights, style_exposures

pytestmark = pytest.mark.unit


D0 = date(2026, 5, 29)  # Friday — the first return date's previous trade date (non-adjacent)
D1 = date(2026, 6, 1)   # Monday — return_dates[0]
D2 = date(2026, 6, 2)   # Tuesday — return_dates[1]
COV_DATE = date(2026, 5, 20)  # factor_covariance dated BEFORE the range -> as-of reused each day


def _fr(td, factor, ret):
    return {"trade_date": td, "factor": factor, "ret": ret}


def _ex(td, code, factor, value):
    return {"trade_date": td, "ts_code": code, "factor": factor, "value": value}


class _FakeRepo:
    """Serves both the per-day (as_of/for_date) and batched interfaces from one dataset."""

    def __init__(self) -> None:
        self.factor_returns = [_fr(D1, "F1", 0.01), _fr(D1, "F2", -0.02)]  # only D1 has factor returns
        self.factor_exposures = [
            _ex(D0, "A", "F1", 0.5), _ex(D0, "A", "F2", -0.3),
            _ex(D1, "A", "F1", 0.4), _ex(D1, "B", "F1", 0.2),
        ]
        self.panel = {
            (D0, "A"): {"mcap": 1.0e9, "industry_code": "801010", "industry_name": "农业"},
            (D1, "A"): {"mcap": 1.1e9, "industry_code": "801010", "industry_name": "农业"},
            (D1, "B"): {"mcap": 2.0e9, "industry_code": "801020", "industry_name": "采掘"},
        }
        self.return_panels = {
            D1: {"as_of": D1.isoformat(), "rows": [{"ts_code": "A", "ret": 0.012, "market_ret": 0.005, "excess_ret": 0.007}], "total_count": 1},
            D2: {"as_of": D2.isoformat(), "rows": [{"ts_code": "A", "ret": -0.004, "market_ret": 0.001, "excess_ret": -0.005}], "total_count": 1},
        }
        self.attribution_return_panels = copy.deepcopy(self.return_panels)
        self.specific_returns = [
            {"trade_date": D1, "ts_code": "A", "specific_return": 0.003, "predicted_return": 0.009, "excess_return": 0.007, "industry_code": "801010"},
        ]
        self.factor_covariance = [
            {"trade_date": COV_DATE, "factor_i": "F1", "factor_j": "F1", "cov": 0.04},
            {"trade_date": COV_DATE, "factor_i": "F2", "factor_j": "F2", "cov": 0.09},
            {"trade_date": COV_DATE, "factor_i": "F1", "factor_j": "F2", "cov": 0.01},
        ]
        self.specific_risk: list[dict[str, Any]] = []  # none -> as-of target=None every day
        self.constituents = [
            {"ts_code": "A", "weight": 100.0, "in_date": date(2026, 1, 1), "out_date": D1},     # active @D0, retired by D1
            {"ts_code": "B", "weight": 100.0, "in_date": D1, "out_date": None},                  # enters @D1
        ]
        self._prev = {D1: D0, D2: D1}

    # ---- shared trade-date helpers ------------------------------------------------
    def open_trade_dates(self, *, start_date, end_date):
        return [d for d in (D1, D2) if start_date <= d <= end_date]

    def previous_trade_date(self, as_of):
        return self._prev.get(as_of)

    # ---- per-day reads (verbatim-original path) -----------------------------------
    def factor_returns_as_of(self, as_of, *, exact=False):
        rows = [r for r in self.factor_returns if (r["trade_date"] == as_of if exact else r["trade_date"] <= as_of)]
        rows.sort(key=lambda r: (r["factor"], r["trade_date"]), reverse=False)
        # DISTINCT ON (factor) ORDER BY factor, trade_date DESC -> keep latest per factor
        latest: dict[str, dict] = {}
        for r in sorted(rows, key=lambda r: (r["factor"], r["trade_date"])):
            latest[r["factor"]] = r
        return [latest[f] for f in sorted(latest)]

    def factor_exposures_as_of(self, as_of, *, ts_codes=None, exact=True):
        any_at = any(r["trade_date"] == as_of for r in self.factor_exposures) if exact else any(r["trade_date"] <= as_of for r in self.factor_exposures)
        if not any_at:
            return []
        target = as_of if exact else max(r["trade_date"] for r in self.factor_exposures if r["trade_date"] <= as_of)
        wanted = {c.upper() for c in ts_codes} if ts_codes else None
        rows = [r for r in self.factor_exposures if r["trade_date"] == target and (wanted is None or r["ts_code"].upper() in wanted)]
        return sorted(rows, key=lambda r: (r["ts_code"], r["factor"]))

    def load_exposure_panel_context(self, as_of, *, ts_codes=None):
        wanted = {c.upper() for c in ts_codes} if ts_codes else None
        return {
            c: dict(ctx) for (d, c), ctx in self.panel.items()
            if d == as_of and (wanted is None or c.upper() in wanted)
        }

    def load_fast_return_panel(self, as_of):
        return self.return_panels.get(as_of) or {"as_of": as_of.isoformat(), "rows": [], "total_count": 0}

    def specific_returns_for_date(self, trade_date, *, ts_codes=None):
        wanted = {c.upper() for c in ts_codes} if ts_codes else None
        rows = [r for r in self.specific_returns if r["trade_date"] == trade_date and (wanted is None or r["ts_code"].upper() in wanted)]
        return sorted(rows, key=lambda r: r["ts_code"])

    def factor_covariance_as_of(self, as_of, *, exact=False):
        candidates = [r["trade_date"] for r in self.factor_covariance if (r["trade_date"] == as_of if exact else r["trade_date"] <= as_of)]
        if not candidates:
            return []
        target = max(candidates)
        return sorted([r for r in self.factor_covariance if r["trade_date"] == target], key=lambda r: (r["factor_i"], r["factor_j"]))

    def specific_risk_as_of(self, as_of, *, ts_codes=None, exact=False):
        candidates = [r["trade_date"] for r in self.specific_risk if (r["trade_date"] == as_of if exact else r["trade_date"] <= as_of)]
        if not candidates:
            return []
        target = max(candidates)
        wanted = {c.upper() for c in ts_codes} if ts_codes else None
        rows = [r for r in self.specific_risk if r["trade_date"] == target and (wanted is None or r["ts_code"].upper() in wanted)]
        return sorted(rows, key=lambda r: r["ts_code"])

    def constituents_as_of(self, index_code, as_of):
        rows = [r for r in self.constituents if r["in_date"] <= as_of and (r["out_date"] is None or as_of < r["out_date"])]
        return sorted(rows, key=lambda r: (-(r["weight"] or 0), r["ts_code"]))

    # ---- batched reads (production path) ------------------------------------------
    def factor_returns_between(self, *, start_date, end_date):
        return sorted([r for r in self.factor_returns if start_date <= r["trade_date"] <= end_date], key=lambda r: (r["trade_date"], r["factor"]))

    def factor_exposures_between(self, *, start_date, end_date, factors=None, ts_codes=None):
        wanted = {c.upper() for c in ts_codes} if ts_codes else None
        rows = [r for r in self.factor_exposures if start_date <= r["trade_date"] <= end_date and (wanted is None or r["ts_code"].upper() in wanted)]
        return sorted(rows, key=lambda r: (r["trade_date"], r["ts_code"], r["factor"]))

    def load_exposure_panel_context_between(self, *, start_date, end_date, ts_codes=None):
        wanted = {str(code).upper() for code in ts_codes or []}
        return sorted(
            [
                {"trade_date": d, "ts_code": c, **ctx}
                for (d, c), ctx in self.panel.items()
                if start_date <= d <= end_date and (not wanted or c.upper() in wanted)
            ],
            key=lambda r: (r["trade_date"], r["ts_code"]),
        )

    def load_attribution_return_panels_between(self, *, previous_by_date, ts_codes=None):
        wanted = {str(code).upper() for code in ts_codes or []}
        return {
            d: {
                **copy.deepcopy(self.attribution_return_panels[d]),
                "rows": [
                    copy.deepcopy(row)
                    for row in self.attribution_return_panels[d]["rows"]
                    if not wanted or str(row.get("ts_code") or "").upper() in wanted
                ],
            }
            for d in previous_by_date
            if d in self.attribution_return_panels
        }

    def specific_returns_between(self, *, start_date, end_date, ts_codes=None):
        wanted = {c.upper() for c in ts_codes} if ts_codes else None
        rows = [r for r in self.specific_returns if start_date <= r["trade_date"] <= end_date and (wanted is None or r["ts_code"].upper() in wanted)]
        return sorted(rows, key=lambda r: (r["trade_date"], r["ts_code"]))

    def factor_covariance_dates(self, *, end_date):
        return sorted({r["trade_date"] for r in self.factor_covariance if r["trade_date"] <= end_date})

    def factor_covariance_for_dates(self, *, dates):
        chosen = {d for d in dates}
        return sorted([r for r in self.factor_covariance if r["trade_date"] in chosen], key=lambda r: (r["trade_date"], r["factor_i"], r["factor_j"]))

    def specific_risk_dates(self, *, end_date):
        return sorted({r["trade_date"] for r in self.specific_risk if r["trade_date"] <= end_date})

    def specific_risk_for_dates(self, *, dates, ts_codes=None):
        chosen = {d for d in dates}
        wanted = {c.upper() for c in ts_codes} if ts_codes else None
        rows = [r for r in self.specific_risk if r["trade_date"] in chosen and (wanted is None or r["ts_code"].upper() in wanted)]
        return sorted(rows, key=lambda r: (r["trade_date"], r["ts_code"]))

    def constituents_between(self, index_code, start_date, end_date):
        rows = [r for r in self.constituents if r["in_date"] <= end_date and (r["out_date"] is None or r["out_date"] > start_date)]
        return sorted(rows, key=lambda r: (-(r["weight"] or 0), r["ts_code"]))

    # date_value passthrough (pit uses pit_data_repository.date_value)
    @staticmethod
    def date_value(value):
        from src.utils.dates import flexible_date_value
        return flexible_date_value(value)


# ---- VERBATIM copy of the pre-PA-5-5 per-day implementation (repo injected) -----------

def _original_build(*, start_date, end_date, holdings_by_date, benchmark_index_code, tolerance, linking_method, repo):
    start = pit._date_or_raise(start_date, "start_date")
    end = pit._date_or_raise(end_date, "end_date")
    if end < start:
        raise ValueError("end_date must be >= start_date")
    holdings_timeline = pit._timeline(holdings_by_date)
    if not holdings_timeline:
        raise ValueError("holdings_by_date is required")
    missing: dict[str, Any] = {}
    periods: list[dict[str, Any]] = []
    residuals: list[float] = []
    for return_date in repo.open_trade_dates(start_date=start, end_date=end):
        exposure_date = repo.previous_trade_date(return_date)
        if exposure_date is None:
            pit._record_missing(missing, "missing_previous_trade_date", return_date.isoformat())
            continue
        holdings = pit._latest_weights(holdings_timeline, exposure_date)
        if holdings is None:
            pit._record_missing(missing, "missing_holdings", return_date.isoformat())
            continue
        period = _original_period(return_date=return_date, exposure_date=exposure_date, holdings=holdings,
                                  benchmark_index_code=benchmark_index_code, tolerance=tolerance, repo=repo)
        if period["status"] == "ok":
            residuals.append(abs(float(period["attribution"]["residual"]["active"])))
        else:
            pit._merge_missing(missing, period.get("missing", {}))
        periods.append(period)
    linked = link_attribution_periods([p["attribution"] for p in periods if p["status"] == "ok"], method=linking_method, tolerance=tolerance)
    max_residual = max(residuals) if residuals else None
    return {
        "status": "ok" if not missing else "partial",
        "period": {"start_date": start.isoformat(), "end_date": end.isoformat(),
                   "period_count": len(periods),
                   "complete_period_count": len([p for p in periods if p["status"] == "ok"])},
        "benchmark_index_code": benchmark_index_code,
        "periods": periods,
        "linked_attribution": linked,
        "reconciliation": {
            "max_abs_active_residual": max_residual, "tolerance": tolerance,
            "within_tolerance": max_residual is None or max_residual <= tolerance,
            "residual_policy": "u is read from persisted specific_returns; residual shows realized return minus persisted X*f+u and is no longer forced to zero by construction.",
        },
        "missing": missing,
        "provenance": {
            "pit": "uses t-1 factor_exposures and t factor_returns/qfq excess returns; all records are <= their period date",
            "specific_return_source": "persisted specific_returns table",
            "specific_return_gate": "verify_specific_returns_against_risk_model compares persisted frozen u with rebuilt persisted-X/f/qfq u",
            "linking_method": linked["method"],
        },
    }


def _original_period(*, return_date, exposure_date, holdings, benchmark_index_code, tolerance, repo):
    benchmark = normalize_constituent_weights(repo.constituents_as_of(benchmark_index_code, exposure_date))
    codes = sorted(set(holdings) | set(benchmark))
    factor_rows = repo.factor_returns_as_of(return_date, exact=True)
    factors = [str(row["factor"]) for row in factor_rows if row.get("factor")]
    factor_returns = [pit.to_float(row.get("ret")) for row in factor_rows if row.get("factor")]
    if not codes or not factors:
        return pit._period_missing(return_date, exposure_date, "missing_factor_returns_or_universe")
    styles = style_exposures(repo.factor_exposures_as_of(exposure_date, ts_codes=codes, exact=True))
    context = repo.load_exposure_panel_context(exposure_date, ts_codes=codes)
    returns = pit._return_map(repo.load_fast_return_panel(return_date))
    persisted_specific = pit._specific_return_map(repo.specific_returns_for_date(return_date, ts_codes=codes))
    cov_rows = repo.factor_covariance_as_of(exposure_date, exact=False)
    specific_var_rows = repo.specific_risk_as_of(exposure_date, ts_codes=codes, exact=False)
    factor_cov = pit._covariance_for_factors(cov_rows, factors)
    specific_var = pit._specific_variance_for_codes(specific_var_rows, codes)
    exposures = [pit._exposures_for_code(code, factors=factors, styles=styles.get(code, {}), context=context.get(code, {})) for code in codes]
    realized = [returns.get(code) for code in codes]
    specific = [persisted_specific.get(code) for code in codes]
    attribution = single_period_attribution(
        holdings_weights=[float(holdings.get(code, 0.0)) for code in codes],
        benchmark_weights=[float(benchmark.get(code, 0.0)) for code in codes],
        exposures=exposures, factor_returns=factor_returns, specific_returns=specific,
        realized_returns=realized, factor_names=factors, asset_ids=codes,
        factor_covariance=factor_cov, specific_variance=specific_var, tolerance=tolerance,
    )
    return {
        "status": "ok" if attribution["status"] == "ok" else "partial",
        "period": {"return_date": return_date.isoformat(), "exposure_date": exposure_date.isoformat()},
        "factor_contributions": attribution["factor_contributions"], "specific": attribution["specific"],
        "returns": attribution["returns"], "residual": attribution["residual"],
        "risk_decomposition": attribution["risk_decomposition"], "attribution": attribution,
        "missing": attribution["coverage"]["missing"],
        "provenance": {
            "factor_returns_date": return_date.isoformat(), "factor_exposures_date": exposure_date.isoformat(),
            "return_panel_date": return_date.isoformat(), "specific_returns_date": return_date.isoformat(),
            "specific_return_source": "persisted specific_returns table",
            "benchmark_as_of": exposure_date.isoformat(),
            "factor_covariance_max_date": pit._max_date(cov_rows), "specific_risk_max_date": pit._max_date(specific_var_rows),
        },
    }


def _run(monkeypatch, holdings_by_date, *, fake=None):
    fake = fake or _FakeRepo()
    monkeypatch.setattr(pit, "risk_model_repository", fake)
    monkeypatch.setattr(pit, "pit_data_repository", fake)
    new = pit.build_attribution_report(
        start_date=D1, end_date=D2, holdings_by_date=holdings_by_date, benchmark_index_code="000300.SH",
    )
    old = _original_build(
        start_date=D1, end_date=D2, holdings_by_date=holdings_by_date, benchmark_index_code="000300.SH",
        tolerance=pit.ATTRIBUTION_LINKING_TOLERANCE, linking_method="carino", repo=fake,
    )
    return new, old


def test_report_dict_is_byte_identical_to_per_day_path(monkeypatch) -> None:
    new, old = _run(monkeypatch, {D0: {"A": 1.0}})
    assert new == old  # whole report dict, incl periods/linked/reconciliation/missing/provenance


def test_covers_missing_branch_and_partial_status(monkeypatch) -> None:
    # D2 has no factor_returns -> period 2 hits missing_factor_returns_or_universe (insufficient_data)
    # -> report missing non-empty -> status partial; period 1 (D1) computes ok.
    new, old = _run(monkeypatch, {D0: {"A": 1.0}})
    assert new == old
    assert new["status"] == "partial"
    assert [p["status"] for p in new["periods"]] == ["ok", "insufficient_data"]


def test_holdings_gap_and_no_ok_periods_raise_identically(monkeypatch) -> None:
    # holdings start AFTER the first exposure date -> period 1 misses holdings; period 2 (D2) misses
    # factor returns -> no ok periods -> both paths raise the same ValueError (existing behavior).
    fake = _FakeRepo()
    monkeypatch.setattr(pit, "risk_model_repository", fake)
    monkeypatch.setattr(pit, "pit_data_repository", fake)
    holdings = {D1: {"A": 1.0}}
    with pytest.raises(ValueError, match="no complete periods"):
        pit.build_attribution_report(start_date=D1, end_date=D2, holdings_by_date=holdings, benchmark_index_code="000300.SH")
    with pytest.raises(ValueError, match="no complete periods"):
        _original_build(
            start_date=D1, end_date=D2, holdings_by_date=holdings, benchmark_index_code="000300.SH",
            tolerance=pit.ATTRIBUTION_LINKING_TOLERANCE, linking_method="carino", repo=fake,
        )


def _independent_return_panel_pair(monkeypatch):
    """Run the raw oracle and materialized primitive with an explicit epsilon drift."""
    from src.repositories.risk_model_repository_parts import factor_returns as returns_repo

    quotes = {
        D0: {"A": 100.0, "B": 50.0, "D": 30.0, "E": 80.0},
        D1: {"A": 110.0, "B": 50.0, "C": 20.0, "D": 33.0},
        D2: {"A": 121.0, "B": 50.0, "C": 21.0, "D": 36.3, "E": 88.0},
    }
    adjustments = {
        D0: {"A": 1.0, "B": 1.0, "D": 1.0, "E": 1.0},
        D1: {"A": 1.0, "B": 1.0, "D": 1.0},  # C missing adj; E suspended
        D2: {"A": 1.0, "B": 1.0, "D": 1.0, "E": 1.0},
    }
    basics = {
        D1: {"A": 1000.0, "B": 500.0, "C": 400.0},  # D has a return but no weight
        D2: {"A": 1100.0, "B": 500.0, "D": 200.0, "E": 300.0},
    }
    calls = {"oracle": 0, "batch": 0}

    def quote_rows(trade_date):
        return [
            {"ts_code": code, "close": value}
            for code, value in sorted(quotes.get(trade_date, {}).items(), reverse=True)
        ]

    def adj_rows(trade_date):
        return [
            {"ts_code": code, "adj_factor": value}
            for code, value in sorted(adjustments.get(trade_date, {}).items(), reverse=True)
        ]

    def basic_rows(trade_date):
        return [
            {"ts_code": code, "total_mv": value}
            for code, value in sorted(basics.get(trade_date, {}).items(), reverse=True)
        ]

    oracle_panels: dict[date, dict[str, Any]] = {}

    def batch_rows():
        rows = []
        for trade_date, panel in oracle_panels.items():
            for row in panel["rows"]:
                # The true materialized probe measured a machine-epsilon difference.
                # Keep that evidence in the fixture instead of returning the oracle object.
                epsilon = 1.0e-17 if row["ts_code"] == "A" else 0.0
                rows.append(
                    {
                        "trade_date": trade_date,
                        "requested_prior_trade_date": {D1: D0, D2: D1}[trade_date],
                        "prior_trade_date": {D1: D0, D2: D1}[trade_date],
                        "ts_code": row["ts_code"],
                        "ret": float(row["ret"]) + epsilon,
                        "market_ret": row["market_ret"],
                        "sample_count": len(
                            {item["ts_code"] for item in panel["rows"]}
                            & set(basics[trade_date])
                        ),
                        "query_version": returns_repo.ATTRIBUTION_MARKET_RETURNS_QUERY_VERSION,
                        "updated_at": "2026-07-22T12:00:00+08:00",
                    }
                )
        return rows

    def fake_fetch(sql, params):
        if "WITH requested AS MATERIALIZED" in sql:
            calls["batch"] += 1
            assert sql.count("daily_returns") == 2
            assert "previous_row.trade_date = pair.prior_trade_date" in sql
            assert "attribution_market_returns" in sql
            assert "GROUP BY trade_date" not in sql
            assert params["ts_codes"] == ["A", "B", "C", "D", "E"]
            return batch_rows()
        calls["oracle"] += 1
        if "FROM ts_daily_basic" in sql:
            return basic_rows(params["as_of"])
        if "FROM ts_adj_factors" in sql:
            return adj_rows(params.get("as_of", params.get("prev_date")))
        if "FROM ts_daily_quotes" in sql:
            # The real per-day query orders current quotes by code.  Previous quote
            # order is immaterial because it is consumed into a dictionary.
            rows = quote_rows(params.get("as_of", params.get("prev_date")))
            return sorted(rows, key=lambda row: row["ts_code"]) if "ORDER BY q.ts_code" in sql else rows
        raise AssertionError(sql)

    monkeypatch.setattr(returns_repo, "fetch_all", fake_fetch)
    monkeypatch.setattr(returns_repo, "previous_trade_date", lambda day: {D1: D0, D2: D1}.get(day))
    oracle = {day: returns_repo.load_fast_return_panel(day) for day in (D1, D2)}
    oracle_panels.update(oracle)
    batch = returns_repo.load_attribution_return_panels_between(
        previous_by_date={D1: D0, D2: D1},
        ts_codes=["E", "D", "C", "B", "A"],
    )
    return oracle, batch, calls


def test_attribution_return_batch_is_strictly_close_to_independent_raw_oracle(monkeypatch) -> None:
    oracle, batch, calls = _independent_return_panel_pair(monkeypatch)

    assert calls == {"oracle": 10, "batch": 1}
    for day in (D1, D2):
        assert [row["ts_code"] for row in batch[day]["rows"]] == [
            row["ts_code"] for row in oracle[day]["rows"]
        ]
        for actual, expected in zip(batch[day]["rows"], oracle[day]["rows"], strict=True):
            for field in ("ret", "market_ret", "excess_ret"):
                assert actual[field] == pytest.approx(expected[field], rel=0, abs=5e-16)
    assert next(row for row in batch[D1]["rows"] if row["ts_code"] == "B")["ret"] == 0.0
    assert "C" not in {row["ts_code"] for row in batch[D1]["rows"]}  # missing adj
    assert "D" in {row["ts_code"] for row in batch[D1]["rows"]}  # missing basic only removes weight
    assert "E" not in {row["ts_code"] for row in batch[D2]["rows"]}  # no cross-suspension fallback


def test_final_and_linked_attribution_are_canonical_json_exact(monkeypatch) -> None:
    from src.services.account.account_attribution_service import adapt_attribution_report

    oracle, batch, _calls = _independent_return_panel_pair(monkeypatch)
    fake = _FakeRepo()
    fake.return_panels = oracle
    fake.attribution_return_panels = batch

    new, old = _run(monkeypatch, {D0: {"A": 1.0}}, fake=fake)

    assert adapt_attribution_report(new, start=D1, end=D2) == adapt_attribution_report(
        old, start=D1, end=D2
    )
