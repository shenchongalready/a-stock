from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.api.router import router
from src.quant.data_adapter import market_rows_to_panel
from src.quant.factors import evaluate_factor, get_factor, list_factors
from src.quant.factors.base import delta, ts_mean
from src.quant.factors.registry import FactorRegistryError, validate_formula
from src.services.factor import factor_zoo_service
from src.services.data_sync.task_handlers import known_task_types


GOLDEN_DIR = Path(__file__).parent / "fixtures" / "vibe_trading_factors" / "goldens"
VIBE_TRADING_COMMIT = "c2195b2fb479a9292d2291886045a1f1fc9d4927"


def _market_rows() -> list[dict[str, object]]:
    start = date(2026, 1, 1)
    rows: list[dict[str, object]] = []
    for day in range(35):
        trade_date = start + timedelta(days=day)
        for idx, code in enumerate(("000001.SZ", "000002.SZ", "600000.SH"), start=1):
            close = 10 + idx + day * (0.1 * idx)
            rows.append(
                {
                    "ts_code": code,
                    "trade_date": trade_date,
                    "open": close - 0.1,
                    "high": close + 0.2,
                    "low": close - 0.3,
                    "close": close,
                    "volume": 1000 + day * 10 + idx,
                    "amount": close * (1000 + day * 10 + idx),
                    "turnover_rate": 1.0 + idx * 0.1,
                    "pe_ttm": 10 + idx,
                    "pb": 1 + idx * 0.1,
                    "ps_ttm": 2 + idx * 0.1,
                }
            )
    return rows


def _alpha101_panel() -> dict[str, pd.DataFrame]:
    rng = np.random.RandomState(42)
    idx = pd.date_range("2024-01-01", periods=30, freq="D")
    cols = [f"S{i}" for i in range(5)]
    close = pd.DataFrame(100.0 + np.cumsum(rng.randn(30, 5), axis=0), index=idx, columns=cols).abs() + 1.0
    open_ = close.shift(1).fillna(close.iloc[0])
    high = pd.DataFrame(np.maximum(close.to_numpy(), open_.to_numpy()) + rng.rand(30, 5), index=idx, columns=cols)
    low = pd.DataFrame(np.minimum(close.to_numpy(), open_.to_numpy()) - rng.rand(30, 5), index=idx, columns=cols).abs() + 0.01
    volume = pd.DataFrame(rng.randint(1_000, 100_000, size=(30, 5)).astype(float), index=idx, columns=cols)
    return {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "amount": volume * close,
        "vwap": (high + low + close + open_) / 4.0,
    }


def _gtja_part1_panel() -> dict[str, pd.DataFrame]:
    rng = np.random.RandomState(42)
    idx = pd.date_range("2024-01-01", periods=30, freq="D")
    cols = ["A", "B", "C", "D", "E"]
    close = pd.DataFrame(100.0 + np.cumsum(rng.normal(0, 1, (30, 5)), axis=0), index=idx, columns=cols).abs() + 1.0
    open_ = close.shift(1).fillna(close.iloc[0])
    high = pd.DataFrame(np.maximum(close.to_numpy(), open_.to_numpy()) + rng.uniform(0, 1, (30, 5)), index=idx, columns=cols)
    low = pd.DataFrame(np.minimum(close.to_numpy(), open_.to_numpy()) - rng.uniform(0, 1, (30, 5)), index=idx, columns=cols).abs() + 0.01
    volume = pd.DataFrame(rng.randint(1000, 100000, (30, 5)).astype(float), index=idx, columns=cols)
    return {"open": open_, "high": high, "low": low, "close": close, "volume": volume, "amount": volume * close * 100.0}


def _gtja_part2_panel() -> dict[str, pd.DataFrame]:
    rng = np.random.RandomState(42)
    idx = pd.date_range("2024-01-01", periods=80, freq="D")
    cols = [f"SYM{i}" for i in range(5)]
    close = pd.DataFrame(100.0 + np.cumsum(rng.normal(0, 1, (80, 5)), axis=0), index=idx, columns=cols).abs() + 1.0
    open_ = close.shift(1).fillna(close.iloc[0])
    high = pd.DataFrame(np.maximum(close.to_numpy(), open_.to_numpy()) + rng.uniform(0, 1, (80, 5)), index=idx, columns=cols)
    low = pd.DataFrame(np.minimum(close.to_numpy(), open_.to_numpy()) - rng.uniform(0, 1, (80, 5)), index=idx, columns=cols).abs() + 0.01
    volume = pd.DataFrame(rng.uniform(1e5, 1e7, (80, 5)), index=idx, columns=cols)
    return {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "amount": volume * close,
        "benchmark_close": pd.DataFrame(np.tile(close.mean(axis=1).to_numpy().reshape(-1, 1), (1, 5)), index=idx, columns=cols),
    }


def _qlib_panel() -> dict[str, pd.DataFrame]:
    rng = np.random.RandomState(42)
    idx = pd.date_range("2024-01-01", periods=30, freq="D")
    cols = [f"S{i}" for i in range(5)]
    close = pd.DataFrame(100.0 + np.cumsum(rng.normal(0.0, 1.0, size=(30, 5)), axis=0), index=idx, columns=cols).abs() + 1.0
    open_ = close.shift(1).fillna(close.iloc[0])
    high = pd.DataFrame(np.maximum(close.to_numpy(), open_.to_numpy()) + rng.uniform(0.0, 1.0, size=(30, 5)), index=idx, columns=cols)
    low = pd.DataFrame(np.minimum(close.to_numpy(), open_.to_numpy()) - rng.uniform(0.0, 1.0, size=(30, 5)), index=idx, columns=cols).abs() + 0.01
    volume = pd.DataFrame(rng.randint(1000, 100_000, size=(30, 5)).astype(float), index=idx, columns=cols)
    return {"open": open_, "high": high, "low": low, "close": close, "volume": volume}


def _academic_panel() -> dict[str, pd.DataFrame]:
    rng = np.random.RandomState(42)
    idx = pd.date_range("2024-01-01", periods=300, freq="B")
    cols = [f"C{i:02d}" for i in range(8)]
    close = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.02, size=(300, 8)), axis=0)), index=idx, columns=cols)
    high = close * (1 + np.abs(rng.normal(0, 0.005, size=(300, 8))))
    low = close * (1 - np.abs(rng.normal(0, 0.005, size=(300, 8))))
    open_ = close.shift(1).fillna(close.iloc[0])
    volume = pd.DataFrame(rng.uniform(1e5, 1e7, size=(300, 8)), index=idx, columns=cols)
    return {"open": open_, "high": high, "low": low, "close": close, "volume": volume}


def test_vibe_fusion_a2_catalog_counts_and_license_files() -> None:
    factors = list_factors()
    counts: dict[str, int] = {}
    for factor in factors:
        counts[factor.zoo] = counts.get(factor.zoo, 0) + 1

    assert len(factors) == 452
    assert counts == {"academic": 6, "alpha101": 101, "gtja191": 191, "qlib158": 154}
    assert not Path("src/quant/factors/zoo/catalog.py").exists()
    assert not Path("src/quant/factors/registry_types.py").exists()
    assert Path("src/quant/factors/zoo/alpha101/LICENSE.md").exists()
    assert Path("src/quant/factors/zoo/gtja191/LICENSE.md").exists()
    assert Path("src/quant/factors/zoo/qlib158/LICENSE.md").exists()
    assert Path("src/quant/factors/zoo/qlib158/NOTICE").exists()
    notice = Path("NOTICE").read_text(encoding="utf-8")
    assert "microsoft/qlib@d5379c520f66a39953bad76234a7019a72796fd0" in notice
    assert VIBE_TRADING_COMMIT in notice


def test_vibe_fusion_a2_lookahead_guards_are_pinned() -> None:
    frame = pd.DataFrame({"000001.SZ": [1.0, 2.0, 3.0]})

    with pytest.raises(ValueError, match="delta lag must be >= 1"):
        delta(frame, 0)
    with pytest.raises(ValueError, match="min_periods"):
        ts_mean(frame, 3, min_periods=2)
    with pytest.raises(FactorRegistryError, match="shift"):
        validate_formula("close.shift(-1)")
    with pytest.raises(FactorRegistryError, match="unknown|unregistered"):
        validate_formula("ts_future(close, 5)")


def test_vibe_fusion_a2_evaluate_rejects_registry_external_formula() -> None:
    forged = replace(get_factor("qlib158_kmid"))

    with pytest.raises(FactorRegistryError, match="loaded from registry"):
        evaluate_factor(forged, _qlib_panel())


def test_vibe_fusion_a2_data_adapter_is_pure_dataframe_in_out() -> None:
    panel = market_rows_to_panel(_market_rows())

    assert set(["open", "high", "low", "close", "volume", "amount", "returns"]).issubset(panel)
    assert panel["close"].shape == (35, 3)
    assert panel["returns"].iloc[0].isna().all()
    assert panel["returns"].iloc[1].notna().all()


@pytest.mark.parametrize(
    ("alpha_id", "panel_factory", "index_col"),
    [
        ("alpha101_001", _alpha101_panel, 0),
        ("alpha101_041", _alpha101_panel, 0),
        ("gtja191_001", _gtja_part1_panel, 0),
        ("gtja191_080", _gtja_part1_panel, 0),
        ("gtja191_130", _gtja_part2_panel, 0),
        ("gtja191_191", _gtja_part2_panel, 0),
        ("qlib158_kmid", _qlib_panel, 0),
        ("qlib158_corr10", _qlib_panel, 0),
        ("academic_mkt_rf", _academic_panel, "date"),
        ("academic_carhart_mom", _academic_panel, "date"),
    ],
)
def test_vibe_fusion_a2_sampled_factors_match_upstream_goldens(alpha_id, panel_factory, index_col) -> None:
    actual = evaluate_factor(get_factor(alpha_id), panel_factory())
    expected = pd.read_csv(GOLDEN_DIR / f"{alpha_id}.csv", index_col=index_col, parse_dates=True)

    assert actual.shape == expected.shape
    assert list(actual.columns) == list(expected.columns)
    np.testing.assert_allclose(
        actual.to_numpy(dtype=np.float64),
        expected.to_numpy(dtype=np.float64),
        rtol=1e-6,
        atol=1e-9,
        equal_nan=True,
        err_msg=f"{alpha_id}: drift vs Vibe-Trading golden",
    )


def test_vibe_fusion_a2_routes_and_task_handler_are_registered() -> None:
    routes = {getattr(route, "path", ""): getattr(route, "methods", set()) for route in router.routes}

    assert "GET" in routes["/quant/factors"]
    assert "POST" in routes["/quant/factors/bench"]
    assert "quant.factor_bench" in known_task_types()


def test_vibe_fusion_a2_factor_bench_writes_snapshots_and_validation_cache(monkeypatch) -> None:
    snapshots: list[dict[str, object]] = []
    validation_rows: list[dict[str, object]] = []

    class FakeAnalyticsStore:
        def upsert_factor_snapshots(self, rows, *, ingest_batch_id=None):
            snapshots.extend(rows)
            return len(rows)

    class FakeHistoricalStore:
        def upsert_factor_validation_daily_stats(self, **kwargs):
            validation_rows.extend(kwargs["rows"])
            return len(kwargs["rows"])

    monkeypatch.setattr(factor_zoo_service, "load_market_rows", lambda **_kwargs: _market_rows())
    monkeypatch.setattr(factor_zoo_service, "_ANALYTICS_STORE", FakeAnalyticsStore())
    monkeypatch.setattr(factor_zoo_service, "_HISTORICAL_STORE", FakeHistoricalStore())

    result = factor_zoo_service.run_factor_bench(
        {
            "factor_ids": ["qlib158_kmid"],
            "ts_codes": ["000001.SZ", "000002.SZ", "600000.SH"],
            "start_date": "2026-01-01",
            "end_date": "2026-02-04",
            "horizon_days": 1,
            "window_days": 60,
            "quantiles": 2,
            "min_samples_per_date": 2,
            "max_symbols": 3,
            "validation_only": False,
        }
    )

    assert result["ok"] is True
    assert result["factor_count"] == 1
    assert result["rows_written"] == len(snapshots)
    assert result["stats_written"] == len(validation_rows)
    assert snapshots
    assert snapshots[0]["source"] == "alpha_zoo"
    assert snapshots[0]["metadata"]["guard_status"] == "pass"
    assert validation_rows
    assert result["factors"][0]["rank_ic_mean"] is not None


def test_vibe_fusion_a2_factor_bench_returns_ir_win_rate_and_window(monkeypatch) -> None:
    stats_rows = [
        {
            "trade_date": date(2026, 1, 10),
            "samples": 3,
            "ic": 0.12,
            "rank_ic": 0.1,
            "top_return": 0.03,
            "bottom_return": 0.01,
            "spread": 0.02,
        },
        {
            "trade_date": date(2026, 1, 11),
            "samples": 3,
            "ic": 0.12,
            "rank_ic": 0.2,
            "top_return": 0.0,
            "bottom_return": 0.01,
            "spread": -0.01,
        },
        {
            "trade_date": date(2026, 1, 12),
            "samples": 3,
            "ic": 0.12,
            "rank_ic": 0.3,
            "top_return": 0.01,
            "bottom_return": 0.01,
            "spread": 0.0,
        },
    ]

    class FakeAnalyticsStore:
        def upsert_factor_snapshots(self, rows, *, ingest_batch_id=None):
            return len(rows)

    class FakeHistoricalStore:
        def upsert_factor_validation_daily_stats(self, **kwargs):
            return len(kwargs["rows"])

    monkeypatch.setattr(factor_zoo_service, "load_market_rows", lambda **_kwargs: _market_rows())
    monkeypatch.setattr(factor_zoo_service, "_validation_stats", lambda **_kwargs: stats_rows)
    monkeypatch.setattr(factor_zoo_service, "_ANALYTICS_STORE", FakeAnalyticsStore())
    monkeypatch.setattr(factor_zoo_service, "_HISTORICAL_STORE", FakeHistoricalStore())

    result = factor_zoo_service.run_factor_bench(
        {
            "factor_ids": ["qlib158_kmid"],
            "ts_codes": ["000001.SZ", "000002.SZ", "600000.SH"],
            "start_date": "2026-01-01",
            "end_date": "2026-02-04",
            "horizon_days": 1,
            "window_days": 60,
            "quantiles": 2,
            "min_samples_per_date": 2,
            "max_symbols": 3,
        }
    )

    factor = result["factors"][0]
    assert factor["ir"] is None
    assert factor["win_rate"] == pytest.approx(1 / 3)
    assert factor["window"] == 60
