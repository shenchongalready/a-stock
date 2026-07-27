from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import text as sql_text

from src.infrastructure.postgres import session_scope
from src.services.factor import factor_zoo_service


@pytest.mark.integration
def test_vibe_fusion_a2_aw7_factor_bench_load_market_rows_db_roundtrip() -> None:
    codes = ["TST001.SZ", "TST002.SZ", "TST003.SH"]
    start = date(2035, 1, 3)
    end = start + timedelta(days=69)
    _cleanup(codes, start, end)
    try:
        with session_scope() as session:
            for day in range(70):
                trade_date = start + timedelta(days=day)
                for idx, code in enumerate(codes, start=1):
                    drift = day * (0.04 * idx)
                    close = 10.0 + idx + drift + ((day + idx) % 5) * 0.03
                    open_ = close * (1 - 0.002 * idx)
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
                            "open": open_,
                            "high": close * 1.01,
                            "low": close * 0.99,
                            "close": close,
                            "vol": 1000 + day * 10 + idx,
                            "amount": close * (1000 + day * 10 + idx),
                        },
                    )

        result = factor_zoo_service.run_factor_bench(
            {
                "factor_ids": ["qlib158_kmid"],
                "ts_codes": codes,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "horizon_days": 1,
                "window_days": 60,
                "quantiles": 2,
                "min_samples_per_date": 2,
                "max_symbols": 3,
                "validation_only": False,
            }
        )

        assert result["ok"] is True
        assert result["rows_written"] > 0
        assert result["stats_written"] > 0
        assert result["factors"][0]["rank_ic_mean"] is not None
        with session_scope() as session:
            snapshot_count = session.execute(
                sql_text(
                    """
                    SELECT COUNT(*)
                    FROM ts_factor_snapshots
                    WHERE ts_code = ANY(:codes)
                      AND factor_name = 'qlib158_kmid'
                      AND source = 'alpha_zoo'
                    """
                ),
                {"codes": codes},
            ).scalar_one()
            stats_count = session.execute(
                sql_text(
                    """
                    SELECT COUNT(*)
                    FROM factor_validation_daily_stats
                    WHERE factor = 'qlib158_kmid'
                      AND data_latest_date = :end_date
                    """
                ),
                {"end_date": end},
            ).scalar_one()
        assert snapshot_count > 0
        assert stats_count > 0
    finally:
        _cleanup(codes, start, end)


def _cleanup(codes: list[str], start: date, end: date) -> None:
    with session_scope() as session:
        session.execute(
            sql_text(
                """
                DELETE FROM ts_factor_snapshots
                WHERE ts_code = ANY(:codes)
                  AND factor_name = 'qlib158_kmid'
                  AND factor_date BETWEEN :start AND :end
                """
            ),
            {"codes": codes, "start": start, "end": end},
        )
        session.execute(
            sql_text(
                """
                DELETE FROM factor_validation_daily_stats
                WHERE factor = 'qlib158_kmid'
                  AND data_latest_date BETWEEN :start AND :end
                """
            ),
            {"start": start, "end": end},
        )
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
