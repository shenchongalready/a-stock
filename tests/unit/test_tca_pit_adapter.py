from __future__ import annotations

import statistics
from datetime import date

import pytest

from src.quant.tca import build_tca_liquidity_snapshot, fee_rates_for_date


pytestmark = pytest.mark.unit


def _small_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.quant.tca import pit

    monkeypatch.setattr(pit.cfg, "TCA_ADV_WINDOW_DAYS", 2)
    monkeypatch.setattr(pit.cfg, "TCA_VOL_WINDOW_DAYS", 2)
    monkeypatch.setattr(pit.cfg, "TCA_PARTICIPATION_CAP", 0.10)
    monkeypatch.setattr(pit.cfg, "TCA_CAPACITY_QUANTILE", 0.5)
    monkeypatch.setattr(pit.cfg, "TCA_EXECUTION_DAYS", 1)
    monkeypatch.setattr(pit.cfg, "TCA_SPREAD_METHOD", "high_low_proxy")
    monkeypatch.setattr(pit.cfg, "TCA_IMPACT_COEFFICIENT", 0.5)


def test_liquidity_snapshot_uses_pit_batch_rows_and_ignores_future(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.quant.tca import pit

    _small_windows(monkeypatch)
    calls: list[dict[str, object]] = []

    def fake_fetch_all(sql: str, params: dict[str, object]) -> list[dict[str, object]]:
        calls.append({"sql": sql, "params": params})
        return [
            _quote("000001.SZ", date(2024, 1, 1), close=100.0, amount=90_000.0, high=101.0, low=99.0),
            _quote("000001.SZ", date(2024, 1, 2), close=110.0, amount=100_000.0, high=112.0, low=108.0),
            _quote("000001.SZ", date(2024, 1, 3), close=132.0, amount=110_000.0, high=135.0, low=129.0),
            _quote("000001.SZ", date(2024, 1, 4), close=999.0, amount=999_000.0, high=999.0, low=999.0),
        ]

    tradable_calls: list[tuple[list[str], date | None]] = []

    def fake_tradable_statuses(codes: list[str], *, as_of_date: date | None = None) -> list[dict[str, object]]:
        tradable_calls.append((codes, as_of_date))
        return [{"ts_code": code, "is_tradable": True, "can_enter": True, "can_exit": True, "reasons": []} for code in codes]

    monkeypatch.setattr(pit, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(pit, "tradable_statuses", fake_tradable_statuses)

    snapshot = build_tca_liquidity_snapshot(
        as_of=date(2024, 1, 3),
        target_weights={"000001.SZ": 0.05},
        previous_weights={"000001.SZ": 0.02},
        aum=100_000_000.0,
        universe=["000001.SZ"],
    )

    assert len(calls) == 1
    assert "q.trade_date <= :as_of" in str(calls[0]["sql"])
    assert calls[0]["params"] == {"ts_codes": ["000001.SZ"], "as_of": date(2024, 1, 3), "max_rows": 3}
    assert tradable_calls == [(["000001.SZ"], date(2024, 1, 3))]

    row = snapshot["rows"][0]
    assert row["status"] == "ok"
    assert row["side"] == "buy"
    assert row["trade_notional"] == pytest.approx(3_000_000.0)
    assert row["liquidity"]["latest_trade_date"] == "2024-01-03"
    assert row["liquidity"]["adv_notional"] == pytest.approx(105_000_000.0)
    assert row["liquidity"]["sigma"] == pytest.approx(statistics.stdev([0.10, 0.20]))
    assert row["components"]["explicit_fee"]["components"]["stamp_tax"] == 0.0
    assert row["components"]["participation"]["participation_rate"] == pytest.approx(3_000_000.0 / 105_000_000.0)
    assert snapshot["portfolio_capacity"]["status"] == "ok"
    assert snapshot["provenance"]["pit"] == "quotes/tradable status filtered to <= as_of"


def test_liquidity_snapshot_marks_missing_data_insufficient_without_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.quant.tca import pit

    _small_windows(monkeypatch)
    monkeypatch.setattr(
        pit,
        "fetch_all",
        lambda sql, params: [_quote("000002.SZ", date(2024, 1, 3), close=10.0, amount=None, high=None, low=None)],
    )
    monkeypatch.setattr(
        pit,
        "tradable_statuses",
        lambda codes, *, as_of_date=None: [
            {"ts_code": code, "is_tradable": False, "can_enter": False, "can_exit": False, "reasons": ["suspended_or_no_quote"]}
            for code in codes
        ],
    )

    snapshot = build_tca_liquidity_snapshot(
        as_of=date(2024, 1, 3),
        target_weights={"000002.SZ": 0.01},
        previous_weights={"000002.SZ": 0.00},
        aum=50_000_000.0,
        universe=["000002.SZ"],
    )

    row = snapshot["rows"][0]
    assert row["status"] == "insufficient"
    assert row["data_quality"]["reasons"] == ["insufficient_adv", "insufficient_sigma", "suspended_or_no_quote"]
    assert row["components"]["market_impact"]["status"] == "insufficient"
    assert row["components"]["capacity"]["status"] == "insufficient"
    assert snapshot["portfolio_capacity"]["status"] == "insufficient"


def test_fee_rates_select_stamp_tax_by_trade_date() -> None:
    assert fee_rates_for_date(date(2023, 8, 27), "sell")["stamp_tax_rate"] == pytest.approx(0.001)
    assert fee_rates_for_date(date(2023, 8, 28), "sell")["stamp_tax_rate"] == pytest.approx(0.0005)
    assert fee_rates_for_date(date(2026, 6, 22), "buy")["stamp_tax_rate"] == 0.0


def test_liquidity_snapshot_loads_universe_in_one_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.quant.tca import pit

    _small_windows(monkeypatch)
    fetch_calls = 0

    def fake_fetch_all(sql: str, params: dict[str, object]) -> list[dict[str, object]]:
        nonlocal fetch_calls
        fetch_calls += 1
        assert params["ts_codes"] == ["000001.SZ", "000002.SZ"]
        return [
            _quote("000001.SZ", date(2024, 1, 1), close=10.0, amount=10_000.0),
            _quote("000001.SZ", date(2024, 1, 2), close=11.0, amount=10_000.0),
            _quote("000001.SZ", date(2024, 1, 3), close=12.0, amount=10_000.0),
            _quote("000002.SZ", date(2024, 1, 1), close=20.0, amount=20_000.0),
            _quote("000002.SZ", date(2024, 1, 2), close=21.0, amount=20_000.0),
            _quote("000002.SZ", date(2024, 1, 3), close=22.0, amount=20_000.0),
        ]

    monkeypatch.setattr(pit, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(
        pit,
        "tradable_statuses",
        lambda codes, *, as_of_date=None: [{"ts_code": code, "is_tradable": True, "reasons": []} for code in codes],
    )

    snapshot = build_tca_liquidity_snapshot(
        as_of=date(2024, 1, 3),
        target_weights={"000001.SZ": 0.02, "000002.SZ": 0.03},
        previous_weights={},
        aum=10_000_000.0,
        universe=["000001.SZ", "000002.SZ"],
    )

    assert fetch_calls == 1
    assert [row["ts_code"] for row in snapshot["rows"]] == ["000001.SZ", "000002.SZ"]


def _quote(
    ts_code: str,
    trade_date: date,
    *,
    close: float,
    amount: float | None,
    high: float | None = None,
    low: float | None = None,
    adj_factor: float = 1.0,
) -> dict[str, object]:
    return {
        "ts_code": ts_code,
        "trade_date": trade_date,
        "high": high if high is not None else close * 1.01,
        "low": low if low is not None else close * 0.99,
        "close": close,
        "amount": amount,
        "adj_factor": adj_factor,
    }
