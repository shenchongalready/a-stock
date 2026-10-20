from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import text as sql_text

from src.infrastructure.postgres import session_scope
from src.services.stock import quant_backtest_service


@pytest.mark.integration
def test_vibe_fusion_a3_backtest_persists_timescale_run_and_equity_points() -> None:
    codes = ["BT3001.SZ", "BT3002.SH"]
    start = date(2036, 1, 2)
    end = start + timedelta(days=89)
    run_id: str | None = None
    _cleanup(codes, start, end, run_id=None)
    try:
        with session_scope() as session:
            for day in range(90):
                trade_date = start + timedelta(days=day)
                cycle = day % 18
                for idx, code in enumerate(codes, start=1):
                    close = 12.0 + idx * 2.0 + cycle * 0.16 + day * 0.02
                    session.execute(
                        sql_text(
                            """
                            INSERT INTO ts_daily_quotes (
                                ts_code, trade_date, open, high, low, close, vol, amount
                            )
                            VALUES (
                                :ts_code, :trade_date, :open, :high, :low, :close, :vol, :amount
                            )
                            ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                                open = EXCLUDED.open,
                                high = EXCLUDED.high,
                                low = EXCLUDED.low,
                                close = EXCLUDED.close,
                                vol = EXCLUDED.vol,
                                amount = EXCLUDED.amount
                            """
                        ),
                        {
                            "ts_code": code,
                            "trade_date": trade_date,
                            "open": close * 0.998,
                            "high": close * 1.01,
                            "low": close * 0.99,
                            "close": close,
                            "vol": 2000 + day * 7 + idx,
                            "amount": close * (2000 + day * 7 + idx),
                        },
                    )

        result = quant_backtest_service.run_backtest(
            {
                "ts_codes": codes,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "params": {"fast": 3, "slow": 8},
                "seed": 42,
                "validation": {
                    "monte_carlo": {"n_simulations": 50},
                    "bootstrap": {"n_bootstrap": 50},
                    "walk_forward": {"n_windows": 3},
                },
                "max_symbols": 2,
            }
        )
        run_id = str(result["run_id"])

        assert result["timescale_synced"]["runs"] == 1
        assert result["timescale_synced"]["equity_points"] == len(result["equity_curve"])
        with session_scope() as session:
            run_count = session.execute(
                sql_text("SELECT COUNT(*) FROM ts_backtest_runs WHERE run_id = :run_id"),
                {"run_id": run_id},
            ).scalar_one()
            point_count = session.execute(
                sql_text("SELECT COUNT(*) FROM ts_backtest_equity_points WHERE run_id = :run_id"),
                {"run_id": run_id},
            ).scalar_one()
        assert run_count == 1
        assert point_count == len(result["equity_curve"])
    finally:
        _cleanup(codes, start, end, run_id=run_id)


def _cleanup(codes: list[str], start: date, end: date, *, run_id: str | None) -> None:
    with session_scope() as session:
        if run_id:
            session.execute(sql_text("DELETE FROM ts_backtest_equity_points WHERE run_id = :run_id"), {"run_id": run_id})
            session.execute(sql_text("DELETE FROM ts_backtest_runs WHERE run_id = :run_id"), {"run_id": run_id})
        session.execute(
            sql_text(
                """
                DELETE FROM ts_daily_quotes
                WHERE ts_code = ANY(:codes)
                  AND trade_date BETWEEN :start AND :end
                """
            ),
            {"codes": codes, "start": start, "end": end},
        )
