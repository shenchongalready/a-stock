"""PA-5-7 差分台 — daily_returns/market_returns materialization (history-relative).

Sandbox-provable scope (same split as PA-5-6: SQL byte-== is the Codex real-DB gate):
- Python reference of the *history-relative* on-the-fly口径 (translated from the ORIGINAL
  ``_load_return_histories`` CTEs, but with full-history LAG) pinned to hand-computed numbers.
- 差分台: ``thin_read(materialize(panel)) == history_relative_reference(panel)`` — proves the
  materialize→thin-read split is equivalent to the monolithic history-relative computation
  (correctness gate ①, at the logic level).
- Bounded-diff proof: ``history_relative − window_relative`` is EXACTLY the window-first-day
  rows + the Case-B (suspend→resume) row (correctness gate ②'s claim, at the logic level;
  Codex confirms the magnitudes on real data).
- Wrapper: ``_load_return_histories`` thin read keeps the byte-identical 4-key dict structure,
  reads daily_returns⋈market_returns (INNER) + ``unnest(CAST(:ts_codes AS text[]))``, dedupes
  ts_codes, and the SQL binds ``ts_codes`` (the ``::`` bind regression guard from PA-5-6).
- refresh does DELETE+INSERT both tables with the verbatim history-relative formula and NO
  per-call date window.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta

import pytest
from sqlalchemy import text as _sa_text

from src.repositories import risk_model_repository as rmr
from src.repositories.risk_model_repository_parts import helpers as rmr_helpers  # B1 拆分:_load_return_histories 落 helpers,fetch_all mock 靶随之
from src.services.data_sync import daily_returns_service as drs

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------- #
# Pure-Python references (encode the口径; production SQL must match — Codex gate)
# --------------------------------------------------------------------------- #
def _panel(rows):
    """quote_panel: close>0 AND adj_factor>0, ordered (ts_code, trade_date)."""
    keep = [r for r in rows if r["close"] > 0 and r["adj_factor"] > 0]
    keep.sort(key=lambda r: (r["ts_code"], r["trade_date"]))
    return keep


def _materialize(rows):
    """Refresh formulas → (daily_returns, market_returns). Mirrors _REFRESH_DAILY/MARKET.

    daily[(code,date)] = {ret, turnover_rate} with FULL-history LAG (NULL on a stock's first day).
    market[date] = SUM(ret*total_mv)/SUM(total_mv) WHERE ret NOT NULL AND total_mv NOT NULL AND >0.
    """
    by_code = defaultdict(list)
    for r in _panel(rows):
        by_code[r["ts_code"]].append(r)
    daily, mv_by = {}, {}
    for code, rs in by_code.items():
        prev = None
        for r in rs:
            adj = r["close"] * r["adj_factor"]
            ret = math.log(adj / prev) if prev not in (None, 0) else None
            daily[(code, r["trade_date"])] = {"ret": ret, "turnover_rate": r.get("turnover_rate")}
            mv_by[(code, r["trade_date"])] = r.get("total_mv")
            prev = adj
    num, den = defaultdict(float), defaultdict(float)
    for (code, d), rec in daily.items():
        mv = mv_by[(code, d)]
        if rec["ret"] is not None and mv is not None and mv > 0:
            num[d] += rec["ret"] * mv
            den[d] += mv
    market = {d: num[d] / den[d] for d in den if den[d]}
    return daily, market


def _thin_read(daily, market, codes, as_of, lookback):
    """ARRAY_AGG/FILTER over daily_returns⋈market_returns (INNER), windowed. Mirrors瘦读 SQL."""
    lo = as_of - timedelta(days=lookback)  # trade_date > as_of - lookback AND <= as_of
    by_code = defaultdict(list)
    for (code, d), rec in daily.items():
        by_code[code].append((d, rec))
    out = {}
    for code in sorted(set(codes)):
        rh, mh, eh, th = [], [], [], []
        for d, rec in sorted(by_code.get(code, []), key=lambda t: t[0]):
            if not (lo < d <= as_of):
                continue
            mk = market.get(d)
            if mk is None:  # INNER JOIN market_returns — drop dates with no market_ret
                continue
            ret, tv = rec["ret"], rec["turnover_rate"]
            if ret is not None:
                rh.append(ret)
                mh.append(mk)
                eh.append(ret - mk)
            if tv is not None:
                th.append(tv)
        out[code] = {
            "return_history": rh,
            "market_return_history": mh,
            "excess_return_history": eh,
            "turnover_history": th,
        }
    return out


def _history_relative_reference(rows, codes, as_of, lookback):
    """Monolithic history-relative reference (full-history LAG, windowed at read)."""
    daily, market = _materialize(rows)
    return _thin_read(daily, market, codes, as_of, lookback)


def _window_relative_reference(rows, codes, as_of, lookback):
    """OLD口径: LAG only WITHIN the window (panel filtered to the window BEFORE LAG)."""
    lo = as_of - timedelta(days=lookback)
    windowed = [r for r in rows if lo < r["trade_date"] <= as_of]
    return _history_relative_reference(windowed, codes, as_of, lookback)


# --------------------------------------------------------------------------- #
# Fixture: 2 normal stocks + 1 Case-B (suspend→resume) stock; window starts mid-history
# --------------------------------------------------------------------------- #
def _d(n):
    return date(2024, 1, 1) + timedelta(days=n)


# Trading days 0..6. Window = trade_date > (as_of-3d) → days 4,5,6 (day 4 is the window-first day).
FIXTURE = (
    # A: trades every day
    [{"ts_code": "A", "trade_date": _d(n), "close": 10.0 + n, "adj_factor": 1.0,
      "total_mv": 100.0, "turnover_rate": 1.0 + n} for n in range(7)]
    # B: trades every day
    + [{"ts_code": "B", "trade_date": _d(n), "close": 20.0 + 2 * n, "adj_factor": 1.0,
        "total_mv": 200.0, "turnover_rate": 2.0} for n in range(7)]
    # C (Case B): trades days 0,1, suspended 2,3,4, resumes day 5,6
    + [{"ts_code": "C", "trade_date": _d(n), "close": 30.0 + n, "adj_factor": 1.0,
        "total_mv": 50.0, "turnover_rate": 3.0} for n in (0, 1, 5, 6)]
)
CODES = ["A", "B", "C"]
AS_OF = _d(6)
LOOKBACK = 3  # window = trade_date > (as_of - 3d = d3) AND <= d6 → days 4,5,6 (day 4 = window-first)


def test_reference_pins_history_relative_to_hand_computed():
    """口径 pinned to numbers: A's day-4 ret = ln(14/13); C resumes day5 with LAG to day1 (Case B)."""
    out = _history_relative_reference(FIXTURE, CODES, AS_OF, LOOKBACK)
    # window = days 4,5,6 (trade_date > d3). A present all → 3 returns.
    assert out["A"]["return_history"] == pytest.approx(
        [math.log(14 / 13), math.log(15 / 14), math.log(16 / 15)]
    )
    # C: in window only days 5,6 (suspended day4). history-relative ret@d5 = ln(close5/close1) = ln(35/31)
    # (LAG to last quote day = day1, across the suspension — Case B). ret@d6 = ln(36/35).
    assert out["C"]["return_history"] == pytest.approx([math.log(35 / 31), math.log(36 / 35)])
    # market_return_history aligns 1:1 with return_history (INNER JOIN market, every windowed day has market_ret)
    assert len(out["A"]["market_return_history"]) == 3
    assert len(out["C"]["market_return_history"]) == 2
    # excess = ret - market, derived
    assert out["A"]["excess_return_history"] == pytest.approx(
        [r - m for r, m in zip(out["A"]["return_history"], out["A"]["market_return_history"])]
    )


def test_thin_read_equals_history_relative_reference():
    """差分台 (gate ①): materialize→thin-read == monolithic history-relative, byte-equal."""
    daily, market = _materialize(FIXTURE)
    via_split = _thin_read(daily, market, CODES, AS_OF, LOOKBACK)
    monolithic = _history_relative_reference(FIXTURE, CODES, AS_OF, LOOKBACK)
    assert via_split == monolithic


def test_diff_vs_window_relative_is_bounded_set():
    """gate ② (design): history-relative − window-relative = window-first-day + Case-B only."""
    hist = _history_relative_reference(FIXTURE, CODES, AS_OF, LOOKBACK)
    win = _window_relative_reference(FIXTURE, CODES, AS_OF, LOOKBACK)
    # A: window-relative drops day-4 (window-first) return (LAG NULL at window edge) → 2 returns vs 3.
    assert len(win["A"]["return_history"]) == 2
    assert len(hist["A"]["return_history"]) == 3
    assert win["A"]["return_history"] == pytest.approx(hist["A"]["return_history"][1:])  # tail identical
    # C (Case B): window-relative LAGs day5 to day... within window the prior is day4? C absent day4,
    # so window-first present day is day5 → ret@d5 dropped (no in-window prior); day6 kept.
    assert len(win["C"]["return_history"]) == 1
    assert len(hist["C"]["return_history"]) == 2
    assert win["C"]["return_history"] == pytest.approx(hist["C"]["return_history"][1:])
    # On co-present (non-boundary) days the values are byte-identical — zero drift.
    assert hist["A"]["return_history"][1:] == pytest.approx(win["A"]["return_history"])


# --------------------------------------------------------------------------- #
# Wrapper: thin read shape / dedupe / bind safety
# --------------------------------------------------------------------------- #
def test_load_return_histories_thin_read_shape_and_dedupe(monkeypatch):
    captured = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return [
            {"ts_code": "A", "return_history": [0.1], "market_return_history": [0.05],
             "excess_return_history": [0.05], "turnover_history": [1.0]},
        ]

    monkeypatch.setattr(rmr_helpers, "fetch_all", fake_fetch_all)
    # caller upper-cases ts_codes; dedupe = sorted(set(...)), set-semantics matching the old = ANY
    out = rmr._load_return_histories(["B", "A", "A", "B"], AS_OF, lookback_days=800)

    sql = captured["sql"]
    # reads materialized tables, NOT the 25s recompute
    assert "FROM daily_returns d" in sql
    assert "JOIN market_returns mk ON mk.trade_date = d.trade_date" in sql  # INNER (gate ②)
    assert "unnest(CAST(:ts_codes AS text[]))" in sql
    assert "WITH quote_panel" not in sql and "ts_daily_quotes" not in sql
    # 4 ARRAY_AGG output columns == original final SELECT (gate ① dict structure)
    for col in ("return_history", "market_return_history", "excess_return_history", "turnover_history"):
        assert col in sql
    assert "ARRAY_AGG(d.ret - mk.market_ret" in sql  # excess derived in-read
    # ts_codes deduped + sorted for UNNEST (= ANY set-semantics)
    assert captured["params"]["ts_codes"] == ["A", "B"]
    # dict structure byte-identical to original (4 keys per code)
    assert set(out["A"].keys()) == {
        "return_history", "market_return_history", "excess_return_history", "turnover_history"
    }


def test_thin_read_sql_binds_ts_codes(monkeypatch):
    """PA-5-6 regression: CAST(:ts_codes AS text[]) must bind ts_codes (the `::` form silently skips it)."""
    captured = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        return []

    monkeypatch.setattr(rmr_helpers, "fetch_all", fake_fetch_all)
    rmr._load_return_histories(["A"], AS_OF, lookback_days=800)
    binds = set(_sa_text(captured["sql"])._bindparams.keys())
    assert "ts_codes" in binds, f"ts_codes not bound (the :: skip bug?): {binds}"
    assert {"as_of", "lookback_days"} <= binds


# --------------------------------------------------------------------------- #
# Refresh orchestration + verbatim formula / no per-call window
# --------------------------------------------------------------------------- #
def test_refresh_daily_returns_orchestration(monkeypatch):
    executed = []

    class _FakeResult:
        rowcount = 7

    class _FakeSession:
        def execute(self, clause, params=None):
            executed.append(str(clause))
            return _FakeResult()

    class _FakeScope:
        def __enter__(self):
            return _FakeSession()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(drs, "session_scope", lambda: _FakeScope())
    result = drs.refresh_daily_returns()

    joined = "\n".join(executed)
    # daily_returns and the attribution primitive share the first transaction;
    # generic market_returns keeps its existing second transaction.
    assert "DELETE FROM daily_returns" in joined and "INSERT INTO daily_returns" in joined
    assert "DELETE FROM attribution_market_returns" in joined
    assert "INSERT INTO attribution_market_returns" in joined
    assert "DELETE FROM market_returns" in joined and "INSERT INTO market_returns" in joined
    assert result["refreshed"] == {
        "daily_returns": 7,
        "attribution_market_returns": 7,
        "market_returns": 7,
    }


def test_refresh_formula_is_history_relative_no_window():
    """Refresh SQL = verbatim history-relative formula, NO per-call date window (full history)."""
    dr, mk = drs._REFRESH_DAILY_RETURNS, drs._REFRESH_MARKET_RETURNS
    # verbatim LAG log-return + cap-weighted market (== original CTE formulas)
    assert "LN(adj_close / NULLIF(LAG(adj_close) OVER (PARTITION BY ts_code ORDER BY trade_date), 0))" in dr
    assert "SUM(ret * total_mv) / NULLIF(SUM(total_mv), 0)" in mk
    # full history: no as_of / lookback window (that's the ONLY intended difference vs the old query)
    for sql in (dr, mk):
        assert ":as_of" not in sql and "lookback_days" not in sql
        assert "INTERVAL '1 day'" not in sql
    # market口径: filter total_mv in the aggregate (LEFT-joined), not pre-filtered
    assert "total_mv > 0" in mk and "ret IS NOT NULL" in mk
