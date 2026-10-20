#!/usr/bin/env python3
"""Regenerate A3 backtest validation golden from upstream Vibe-Trading.

This script proves `tests/fixtures/vibe_trading_backtest/validation_golden.json`
comes from HKUDS/Vibe-Trading@c2195b2 original code, not from this port.
It intentionally does not import `src.quant.backtest`.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pandas as pd


UPSTREAM_REPO = "https://github.com/HKUDS/Vibe-Trading.git"
UPSTREAM_COMMIT = "c2195b2fb479a9292d2291886045a1f1fc9d4927"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkout", type=Path, default=Path("/tmp/Vibe-Trading-a3-backtest-golden"))
    parser.add_argument("--output", type=Path, default=Path("tests/fixtures/vibe_trading_backtest/validation_golden.json"))
    args = parser.parse_args()

    checkout = args.checkout.resolve()
    _ensure_checkout(checkout)
    sys.path.insert(0, str(checkout / "agent"))
    from backtest.models import TradeRecord  # type: ignore  # noqa: PLC0415
    from backtest.validation import bootstrap_sharpe_ci, monte_carlo_test, walk_forward_analysis  # type: ignore  # noqa: PLC0415

    equity, trades = _validation_inputs(TradeRecord)
    golden = {
        "upstream_commit": UPSTREAM_COMMIT,
        "monte_carlo": monte_carlo_test(trades, 1_000_000.0, n_simulations=200, seed=42),
        "bootstrap": bootstrap_sharpe_ci(equity, n_bootstrap=200, confidence=0.95, seed=42),
        "walk_forward": walk_forward_analysis(equity, trades, n_windows=4),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(golden, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"wrote backtest validation golden from {UPSTREAM_COMMIT} to {args.output}")


def _ensure_checkout(path: Path) -> None:
    if not path.exists():
        subprocess.run(["git", "clone", UPSTREAM_REPO, str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "fetch", "--depth", "1", "origin", UPSTREAM_COMMIT], check=True)
    subprocess.run(["git", "-C", str(path), "checkout", "--detach", UPSTREAM_COMMIT], check=True)


def _validation_inputs(trade_record_cls):
    idx = pd.date_range("2026-01-01", periods=40, freq="D")
    returns = [
        0.0,
        0.012,
        -0.004,
        0.006,
        0.009,
        -0.002,
        0.011,
        -0.007,
        0.004,
        0.008,
        -0.003,
        0.010,
        0.002,
        -0.006,
        0.012,
        0.003,
        -0.002,
        0.009,
        -0.005,
        0.004,
        0.011,
        -0.003,
        0.006,
        0.007,
        -0.004,
        0.010,
        0.002,
        -0.005,
        0.008,
        0.003,
        -0.002,
        0.006,
        0.009,
        -0.006,
        0.004,
        0.011,
        -0.003,
        0.005,
        0.007,
        -0.002,
    ]
    equity = pd.Series(1_000_000.0, index=idx)
    for index in range(1, len(idx)):
        equity.iloc[index] = equity.iloc[index - 1] * (1 + returns[index])
    pnls = [12000, -4500, 8000, 11000, -3500, 9000, 5000, -2500, 7000, 6000]
    trades = [
        trade_record_cls(
            symbol="000001.SZ",
            direction=1,
            entry_price=10.0,
            exit_price=10.0 + pnl / 10000,
            entry_time=idx[index * 3],
            exit_time=idx[index * 3 + 2],
            size=10000,
            leverage=1.0,
            pnl=float(pnl),
            pnl_pct=float(pnl / 100000),
            exit_reason="signal",
            holding_bars=2,
            commission=0.0,
        )
        for index, pnl in enumerate(pnls)
    ]
    return equity, trades


if __name__ == "__main__":
    main()
