from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.market.market_signal_coverage_service import (
    build_market_signal_backfill_plan,
    build_market_signal_coverage_report,
    build_market_signal_quality_report,
    render_market_signal_quality_markdown,
)


pytestmark = pytest.mark.slow


def test_db002f_market_signal_coverage_reports_priority_gaps() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998401.SZ"
    dates = [date(2026, 6, 1), date(2026, 6, 2)]
    try:
        with session_scope() as session:
            for d in dates:
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_quotes (
                            ts_code, trade_date, open, high, low, close,
                            pre_close, pct_chg, vol, amount
                        )
                        VALUES (:ts_code, :trade_date, 1, 1, 1, 1, 1, 0, 1, 1)
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET close = EXCLUDED.close
                        """
                    ),
                    {"ts_code": ts_code, "trade_date": d},
                )
            session.execute(
                text(
                    """
                    INSERT INTO ts_stock_fund_flows (
                        ts_code, trade_date, provider, frequency, main_net,
                        source_quality, raw, ingest_batch_id
                    )
                    VALUES (:ts_code, :trade_date, 'pytest', 'daily', 100, 'primary', '{}'::jsonb, 'pytest-db002f')
                    ON CONFLICT (ts_code, trade_date, provider, frequency) DO UPDATE SET main_net = EXCLUDED.main_net
                    """
                ),
                {"ts_code": ts_code, "trade_date": dates[0]},
            )
            session.execute(
                text(
                    """
                    INSERT INTO ts_ths_hot_stocks (
                        snapshot_time, trade_date, ts_code, hot_type, list_type,
                        provider, rank_order, code, name, concept_tags, raw,
                        ingest_batch_id
                    )
                    VALUES (
                        :snapshot_time, :trade_date, :ts_code, 'day', 'normal',
                        'pytest', 1, '998401', '覆盖测试', '[]'::jsonb, '{}'::jsonb,
                        'pytest-db002f'
                    )
                    ON CONFLICT (snapshot_time, ts_code, hot_type, list_type) DO UPDATE SET name = EXCLUDED.name
                    """
                ),
                {"snapshot_time": datetime(2026, 6, 1, 15, 0), "trade_date": dates[0], "ts_code": ts_code},
            )

        report = build_market_signal_coverage_report(days=4000, max_symbols=1, ts_codes=[ts_code])
        fund_flow = report["checks"]["stock_fund_flow_daily"]

        assert report["status"] == "ready_with_gaps"
        assert fund_flow["missing_symbol_count"] == 1
        assert fund_flow["missing_symbols"][0]["ts_code"] == ts_code
        assert fund_flow["missing_symbols"][0]["missing_trade_days"] >= 1
        assert "ths_hot_stocks" in report["checks"]

        plan = build_market_signal_backfill_plan(days=4000, max_symbols=1, ts_codes=[ts_code])
        assert any(action["action"] == "fetch_historical_daily_fund_flow" for action in plan["actions"])
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_stock_fund_flows WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_stock_fund_flow_minutes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_ths_hot_stocks WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_dragon_tiger_details WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_db002f_market_signal_plan_can_align_to_quote_history_start() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    ts_code = "998402.SZ"
    dates = [date(2020, 1, 2), date(2026, 6, 1)]
    try:
        with session_scope() as session:
            for d in dates:
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_quotes (
                            ts_code, trade_date, open, high, low, close,
                            pre_close, pct_chg, vol, amount
                        )
                        VALUES (:ts_code, :trade_date, 1, 1, 1, 1, 1, 0, 1, 1)
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET close = EXCLUDED.close
                        """
                    ),
                    {"ts_code": ts_code, "trade_date": d},
                )

        plan = build_market_signal_backfill_plan(
            days=365,
            max_symbols=1,
            ts_codes=[ts_code],
            align_to_quote_history_start=True,
        )
        action = next(item for item in plan["actions"] if item["dataset"] == "stock_fund_flow_daily")

        assert plan["align_to_quote_history_start"] is True
        assert action["start_date"] == "2020-01-02"
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_stock_fund_flows WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_db002f_quality_report_distinguishes_active_and_stale_gaps() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    active_code = "998403.SZ"
    stale_code = "998404.SZ"
    try:
        with session_scope() as session:
            for ts_code, trade_date in (
                (active_code, date(2026, 6, 1)),
                (active_code, date(2026, 6, 2)),
                (stale_code, date(2025, 1, 2)),
            ):
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_quotes (
                            ts_code, trade_date, open, high, low, close,
                            pre_close, pct_chg, vol, amount
                        )
                        VALUES (:ts_code, :trade_date, 1, 1, 1, 1, 1, 0, 1, 1)
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET close = EXCLUDED.close
                        """
                    ),
                    {"ts_code": ts_code, "trade_date": trade_date},
                )
            session.execute(
                text(
                    """
                    INSERT INTO ts_stock_fund_flows (
                        ts_code, trade_date, provider, frequency, main_net,
                        source_quality, raw, ingest_batch_id
                    )
                    VALUES (:ts_code, :trade_date, 'pytest', 'daily', 100, 'primary', '{}'::jsonb, 'pytest-db002f-quality')
                    ON CONFLICT (ts_code, trade_date, provider, frequency) DO UPDATE SET main_net = EXCLUDED.main_net
                    """
                ),
                {"ts_code": active_code, "trade_date": date(2026, 6, 1)},
            )

        report = build_market_signal_quality_report(
            start=date(2025, 1, 1),
            end=date(2026, 6, 2),
            ts_codes=[active_code, stale_code],
            active_lag_days=10,
        )
        daily = report["datasets"]["stock_fund_flow_daily"]

        assert report["status"] == "ready_with_gaps"
        assert daily["eligible_quote_symbols"] == 2
        assert daily["active_missing_symbols"] == 1
        assert daily["historical_only_missing_symbols"] == 1
        assert daily["missing_points"] == 2
        assert "active daily fund-flow symbols" in report["blockers"][0]
        markdown = render_market_signal_quality_markdown(report)
        assert "Daily Fund Flow" in markdown
        assert active_code in markdown
    finally:
        with session_scope() as session:
            for ts_code in (active_code, stale_code):
                session.execute(text("DELETE FROM ts_stock_fund_flows WHERE ts_code = :ts_code"), {"ts_code": ts_code})
                session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
