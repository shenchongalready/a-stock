#!/usr/bin/env python3
"""Regenerate A2 golden CSVs from upstream Vibe-Trading, not from this port.

The script checks out HKUDS/Vibe-Trading at the pinned commit and imports
`agent/src.factors.registry.Registry` from that checkout. It intentionally
does not import `src.quant.factors`.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd


UPSTREAM_REPO = "https://github.com/HKUDS/Vibe-Trading.git"
UPSTREAM_COMMIT = "c2195b2fb479a9292d2291886045a1f1fc9d4927"
SAMPLED = {
    "alpha101": ("alpha101_001", "alpha101_005", "alpha101_011", "alpha101_041", "alpha101_054"),
    "gtja_part1": ("gtja191_001", "gtja191_005", "gtja191_017", "gtja191_042", "gtja191_080"),
    "gtja_part2": ("gtja191_101", "gtja191_130", "gtja191_150", "gtja191_175", "gtja191_191"),
    "qlib158": ("qlib158_kmid", "qlib158_ma5", "qlib158_std20", "qlib158_corr10", "qlib158_vsumd20"),
    "academic": ("academic_mkt_rf", "academic_smb", "academic_carhart_mom"),
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", type=Path, default=Path("/tmp/Vibe-Trading-a2-goldens"))
    parser.add_argument("--output", type=Path, default=Path("tests/fixtures/vibe_trading_factors/goldens"))
    args = parser.parse_args()

    checkout = args.checkout.resolve()
    output = args.output.resolve()
    _ensure_checkout(checkout)
    sys.path.insert(0, str(checkout / "agent"))
    from src.factors.registry import Registry  # type: ignore  # noqa: PLC0415

    registry = Registry()
    output.mkdir(parents=True, exist_ok=True)
    panels = {
        "alpha101": _alpha101_panel(),
        "gtja_part1": _gtja_part1_panel(),
        "gtja_part2": _gtja_part2_panel(),
        "qlib158": _qlib_panel(),
        "academic": _academic_panel(),
    }
    for group, factor_ids in SAMPLED.items():
        for factor_id in factor_ids:
            result = registry.compute(factor_id, panels[group])
            index_label = "date" if group == "academic" else None
            result.to_csv(output / f"{factor_id}.csv", index_label=index_label)
    print(f"wrote {sum(len(v) for v in SAMPLED.values())} goldens from {UPSTREAM_COMMIT} to {output}")


def _ensure_checkout(path: Path) -> None:
    if not path.exists():
        subprocess.run(["git", "clone", UPSTREAM_REPO, str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "fetch", "--depth", "1", "origin", UPSTREAM_COMMIT], check=True)
    subprocess.run(["git", "-C", str(path), "checkout", "--detach", UPSTREAM_COMMIT], check=True)


def _alpha101_panel() -> dict[str, pd.DataFrame]:
    rng = np.random.RandomState(42)
    idx = pd.date_range("2024-01-01", periods=30, freq="D")
    cols = [f"S{i}" for i in range(5)]
    close = pd.DataFrame(100.0 + np.cumsum(rng.randn(30, 5), axis=0), index=idx, columns=cols).abs() + 1.0
    open_ = close.shift(1).fillna(close.iloc[0])
    high = pd.DataFrame(np.maximum(close.to_numpy(), open_.to_numpy()) + rng.rand(30, 5), index=idx, columns=cols)
    low = pd.DataFrame(np.minimum(close.to_numpy(), open_.to_numpy()) - rng.rand(30, 5), index=idx, columns=cols).abs() + 0.01
    volume = pd.DataFrame(rng.randint(1_000, 100_000, size=(30, 5)).astype(float), index=idx, columns=cols)
    return {"open": open_, "high": high, "low": low, "close": close, "volume": volume, "amount": volume * close, "vwap": (high + low + close + open_) / 4.0}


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
    return {"open": open_, "high": high, "low": low, "close": close, "volume": volume, "amount": volume * close, "benchmark_close": pd.DataFrame(np.tile(close.mean(axis=1).to_numpy().reshape(-1, 1), (1, 5)), index=idx, columns=cols)}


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


if __name__ == "__main__":
    main()
