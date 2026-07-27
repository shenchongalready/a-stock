from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from src.api.router import router
from src.quant.backtest.models import TradeRecord
from src.quant.backtest.validation import bootstrap_sharpe_ci, monte_carlo_test, walk_forward_analysis
from src.services.stock import quant_backtest_service
from src.services.data_sync.task_handlers import known_task_types


def _validation_inputs() -> tuple[pd.Series, list[TradeRecord]]:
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
        TradeRecord(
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


def _market_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    start = date(2026, 1, 1)
    for day in range(90):
        trade_date = start + timedelta(days=day)
        cycle = day % 16
        for code, offset in (("000001.SZ", 0.0), ("000002.SZ", 3.0), ("600000.SH", 6.0)):
            close = 10.0 + offset + cycle * 0.18 + day * 0.025
            rows.append(
                {
                    "ts_code": code,
                    "trade_date": trade_date,
                    "open": close - 0.1,
                    "high": close + 0.2,
                    "low": close - 0.2,
                    "close": close,
                    "close_adj": close,
                    "volume": 1000 + day,
                    "amount": close * (1000 + day),
                }
            )
    return rows


def test_vibe_fusion_a3_validation_matches_upstream_golden() -> None:
    golden = json.loads(Path("tests/fixtures/vibe_trading_backtest/validation_golden.json").read_text(encoding="utf-8"))
    equity, trades = _validation_inputs()

    assert golden["upstream_commit"] == "c2195b2fb479a9292d2291886045a1f1fc9d4927"
    assert monte_carlo_test(trades, 1_000_000.0, n_simulations=200, seed=42) == golden["monte_carlo"]
    assert bootstrap_sharpe_ci(equity, n_bootstrap=200, confidence=0.95, seed=42) == golden["bootstrap"]
    assert walk_forward_analysis(equity, trades, n_windows=4) == golden["walk_forward"]


def test_vibe_fusion_a3_run_backtest_writes_run_card(monkeypatch) -> None:
    inserted: list[dict[str, object]] = []

    class FakeStore:
        def insert_backtest_result(self, result, *, ingest_batch_id=None):
            inserted.append({"result": result, "ingest_batch_id": ingest_batch_id})
            return {"run_id": result["run_id"], "runs": 1, "equity_points": len(result["equity_curve"])}

    monkeypatch.setattr(quant_backtest_service, "load_market_rows", lambda **_kwargs: _market_rows())
    monkeypatch.setattr(quant_backtest_service, "_ANALYTICS_STORE", FakeStore())

    result = quant_backtest_service.run_backtest(
        {
            "ts_codes": ["000001.SZ", "000002.SZ", "600000.SH"],
            "start_date": "2026-01-01",
            "end_date": "2026-03-15",
            "params": {"fast": 3, "slow": 8},
            "seed": 42,
            "validation": {
                "monte_carlo": {"n_simulations": 50},
                "bootstrap": {"n_bootstrap": 50, "confidence": 0.95},
                "walk_forward": {"n_windows": 3},
            },
        }
    )

    assert result["ok"] is True
    assert result["monte_carlo_p_value"] is not None
    assert result["bootstrap_sharpe_ci"]["lower"] is not None
    assert result["walk_forward_consistency"] is not None
    assert result["timescale_synced"]["equity_points"] == len(result["equity_curve"])
    run_card = inserted[0]["result"]["run_card"]
    assert run_card["market_scope"] == "A_SHARE_ONLY"
    assert run_card["seed"] == 42
    assert run_card["data_adapter"] == "src.quant.data_adapter.market_rows_to_panel"


def test_vibe_fusion_a3_routes_and_task_handler_are_registered() -> None:
    # 修复车F 顺清预存红(2026-07-11):原 dict 推导 {path: methods} 同 path 覆盖——BE-HANDOFF-008
    # 加 GET /quant/backtest/runs(与 POST 同 path)后 GET 覆掉 POST 造成假红(POST 路由源码在);
    # 改按 path 聚合 methods 并集。
    routes: dict[str, set[str]] = {}
    for route in router.routes:
        routes.setdefault(getattr(route, "path", ""), set()).update(getattr(route, "methods", set()) or set())

    assert "POST" in routes["/quant/backtest/runs"]
    assert "GET" in routes["/quant/backtest/runs/{run_id}"]
    assert "quant.backtest_run" in known_task_types()


def test_vibe_fusion_a3_cuts_crypto_and_global_branches() -> None:
    combined = "\n".join(path.read_text(encoding="utf-8").lower() for path in Path("src/quant/backtest").glob("*.py"))

    assert "ccxt" not in combined
    assert "okx" not in combined
    assert "crypto" not in combined
    assert "global_equity" not in combined
    assert "global_futures" not in combined


def test_vibe_fusion_a2_aw6_golden_script_uses_upstream_not_local_port() -> None:
    source = Path("scripts/generate_vibe_trading_factor_goldens.py").read_text(encoding="utf-8")

    assert "HKUDS/Vibe-Trading" in source
    assert "c2195b2fb479a9292d2291886045a1f1fc9d4927" in source
    assert "from src.factors.registry import Registry" in source
    assert "from src.quant.factors" not in source
    assert "import src.quant.factors" not in source
