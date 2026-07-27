from __future__ import annotations

from pathlib import Path
from datetime import date, datetime, timedelta
import uuid

import pytest
from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.repositories.timescale_store import TimescaleAnalyticsStore
from src.services.ops.announcement_parser_service import backfill_announcement_insights, list_announcement_insights, parse_announcement
from src.services.event_query_service import (
    event_graph_ready,
    list_event_impacts,
    list_event_impacts_for_factor_stats,
    list_events,
    load_candidate_event_impacts,
)
from src.services.ops.historical_research_service import _recover_existing_signal_events
from src.services.market.market_validator_service import validate_event_impacts, validate_one_impact
from src.services.news.news_postprocess_service import backfill_news_postprocess
from src.services.news_service import NewsItem, list_news, retract_news_item, save_news_item


pytestmark = pytest.mark.slow


@pytest.fixture()
def pg_event_ready():
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")
    with session_scope() as session:
        count = int(session.execute(text("SELECT COUNT(*) FROM event_records")).scalar_one())
    if count == 0:
        pytest.skip("event_records not migrated")
    return True


def test_news002_event_graph_queries_postgres(pg_event_ready) -> None:
    assert event_graph_ready() is True

    events = list_events(limit=3)
    impacts = list_event_impacts(limit=3)

    assert len(events) == 3
    assert events[0]["event_title"]
    assert len(impacts) == 3
    assert impacts[0]["event_title"]
    assert impacts[0]["ts_code"]


def test_news002_event_factor_and_validation_queries_postgres(pg_event_ready) -> None:
    factor_rows = list_event_impacts_for_factor_stats(limit=3)
    candidate_rows = load_candidate_event_impacts(limit=3)

    assert factor_rows
    assert factor_rows[0]["event_id"]
    assert "market_validation" in factor_rows[0]
    assert candidate_rows
    assert candidate_rows[0]["event_id"]


def test_news002_market_validation_reads_timescale_quotes(pg_event_ready) -> None:
    ts_code = f"{900000 + (uuid.uuid4().int % 99999):06d}.SZ"
    base_day = date(2026, 6, 1)
    rows = [
        (ts_code, base_day - timedelta(days=2), 9.5, 900.0),
        (ts_code, base_day - timedelta(days=1), 9.8, 950.0),
        (ts_code, base_day, 10.0, 1000.0),
        (ts_code, base_day + timedelta(days=1), 10.2, 1200.0),
        (ts_code, base_day + timedelta(days=2), 10.4, 1300.0),
        (ts_code, base_day + timedelta(days=3), 10.6, 1400.0),
        (ts_code, base_day + timedelta(days=4), 10.8, 1500.0),
        (ts_code, base_day + timedelta(days=5), 11.0, 1600.0),
    ]
    with session_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO stock_metadata (ts_code, symbol, name, status)
                VALUES (:ts_code, :symbol, '测试事件股', 'L')
                ON CONFLICT (ts_code) DO UPDATE SET
                    name = EXCLUDED.name,
                    status = EXCLUDED.status
                """
            ),
            {"ts_code": ts_code, "symbol": ts_code.split(".")[0]},
        )
        for code, trade_date, close, vol in rows:
            session.execute(
                text(
                    """
                    INSERT INTO ts_daily_quotes (ts_code, trade_date, close, vol)
                    VALUES (:ts_code, :trade_date, :close, :vol)
                    ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                        close = EXCLUDED.close,
                        vol = EXCLUDED.vol
                    """
                ),
                {"ts_code": code, "trade_date": trade_date, "close": close, "vol": vol},
            )
    try:
        validation = validate_one_impact(
            {
                "ts_code": ts_code,
                "event_time": base_day,
                "impact_direction": "positive",
                "final_confidence": 0.6,
            }
        )

        assert validation["status"] == "validated"
        assert validation["verdict"] == "confirmed"
        assert validation["quote_source"] == "postgres_timescale"
        assert validation["event_session"] == "date_only"
        assert validation["base_trade_date"] == (base_day - timedelta(days=1)).isoformat()
        assert validation["effective_trade_date"] == base_day.isoformat()
        assert validation["horizons"]["T+0"]["return_pct"] == pytest.approx(2.041)
        assert validation["horizons"]["T+5"]["return_pct"] == pytest.approx(12.245)
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_event_returns WHERE ts_code = :ts_code"), {"ts_code": ts_code})  # B1-③ 补全(合成码直删·中止安全)
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM stock_metadata WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_news002_market_validation_writes_event_returns_timescale(pg_event_ready) -> None:
    suffix = uuid.uuid4().hex[:8]
    event_id = f"evt-return-{suffix}"
    ts_code = f"{900000 + (uuid.uuid4().int % 99999):06d}.SZ"
    base_day = date(2026, 6, 1)
    event_time = datetime(2026, 6, 1, 9, 30)
    quote_rows = [
        (base_day - timedelta(days=2), 9.5, 900.0),
        (base_day - timedelta(days=1), 9.8, 950.0),
        (base_day, 10.0, 1000.0),
        (base_day + timedelta(days=1), 10.2, 1200.0),
        (base_day + timedelta(days=2), 10.4, 1300.0),
        (base_day + timedelta(days=3), 10.6, 1400.0),
        (base_day + timedelta(days=4), 10.8, 1500.0),
        (base_day + timedelta(days=5), 11.0, 1600.0),
    ]
    try:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO event_records (
                        event_id, event_title, event_summary, event_type,
                        polarity, event_time, final_confidence
                    )
                    VALUES (
                        :event_id, :event_title, :event_summary, 'stock_event',
                        'positive', :event_time, 0.800
                    )
                    """
                ),
                {
                    "event_id": event_id,
                    "event_title": f"测试事件收益写入 {suffix}",
                    "event_summary": "用于验证 ts_event_returns 的测试事件",
                    "event_time": event_time,
                },
            )
            session.execute(
                text(
                    """
                    INSERT INTO stock_metadata (ts_code, symbol, name, status)
                    VALUES (:ts_code, :symbol, '测试事件股', 'L')
                    ON CONFLICT (ts_code) DO UPDATE SET
                        name = EXCLUDED.name,
                        status = EXCLUDED.status
                    """
                ),
                {"ts_code": ts_code, "symbol": ts_code.split(".")[0]},
            )
            session.execute(
                text(
                    """
                    INSERT INTO event_stock_impacts (
                        event_id, ts_code, stock_name, impact_direction,
                        impact_level, mapping_confidence, final_confidence
                    )
                    VALUES (
                        :event_id, :ts_code, '测试事件股', 'positive',
                        'HIGH', 0.700, 0.700
                    )
                    """
                ),
                {"event_id": event_id, "ts_code": ts_code},
            )
            for trade_date, close, vol in quote_rows:
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_quotes (ts_code, trade_date, close, vol)
                        VALUES (:ts_code, :trade_date, :close, :vol)
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                            close = EXCLUDED.close,
                            vol = EXCLUDED.vol
                        """
                    ),
                    {"ts_code": ts_code, "trade_date": trade_date, "close": close, "vol": vol},
                )

        result = validate_event_impacts(limit=1, force=True)
        event_return_rows = TimescaleAnalyticsStore().list_event_returns(event_id=event_id, limit=10)

        assert result["checked"] == 1
        assert result["event_returns_synced"] == 4
        assert {int(row["horizon_days"]) for row in event_return_rows} == {0, 1, 3, 5}
        assert all(row["ts_code"] == ts_code for row in event_return_rows)
        assert any(float(row["return_pct"]) == pytest.approx(12.245) for row in event_return_rows)
        assert event_return_rows[0]["metadata"]["quote_source"] == "postgres_timescale"
        assert event_return_rows[0]["metadata"]["effective_trade_date"] == base_day.isoformat()
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_event_returns WHERE event_id = :event_id"), {"event_id": event_id})
            session.execute(text("DELETE FROM event_stock_impacts WHERE event_id = :event_id"), {"event_id": event_id})
            session.execute(text("DELETE FROM event_records WHERE event_id = :event_id"), {"event_id": event_id})
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM stock_metadata WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_news002_market_validation_maps_weekend_event_to_next_trade_date(pg_event_ready) -> None:
    ts_code = f"{900000 + (uuid.uuid4().int % 99999):06d}.SZ"
    friday = date(2026, 6, 5)
    saturday_event = datetime(2026, 6, 6, 12, 0)
    quote_rows = [
        (friday, 10.0, 1000.0),
        (date(2026, 6, 8), 10.5, 1100.0),
        (date(2026, 6, 9), 10.8, 1200.0),
        (date(2026, 6, 10), 11.0, 1300.0),
        (date(2026, 6, 11), 11.2, 1400.0),
        (date(2026, 6, 12), 11.4, 1500.0),
        (date(2026, 6, 15), 11.6, 1600.0),
    ]
    try:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO stock_metadata (ts_code, symbol, name, status)
                    VALUES (:ts_code, :symbol, '测试周末事件股', 'L')
                    ON CONFLICT (ts_code) DO UPDATE SET name = EXCLUDED.name, status = EXCLUDED.status
                    """
                ),
                {"ts_code": ts_code, "symbol": ts_code.split(".")[0]},
            )
            for trade_date, close, vol in quote_rows:
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_quotes (ts_code, trade_date, close, vol)
                        VALUES (:ts_code, :trade_date, :close, :vol)
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET close = EXCLUDED.close, vol = EXCLUDED.vol
                        """
                    ),
                    {"ts_code": ts_code, "trade_date": trade_date, "close": close, "vol": vol},
                )

        validation = validate_one_impact(
            {
                "ts_code": ts_code,
                "event_time": saturday_event,
                "impact_direction": "positive",
                "final_confidence": 0.6,
            }
        )

        assert validation["status"] == "validated"
        assert validation["event_session"] == "non_trading"
        assert validation["reaction_window_policy"] == "non_trading_to_next_trade_date"
        assert validation["base_trade_date"] == friday.isoformat()
        assert validation["effective_trade_date"] == "2026-06-08"
        assert validation["horizons"]["T+0"]["trade_date"] == "2026-06-08"
        assert validation["horizons"]["T+5"]["trade_date"] == "2026-06-15"
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_event_returns WHERE ts_code = :ts_code"), {"ts_code": ts_code})  # B1-③ 补全(合成码直删·中止安全)
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM stock_metadata WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_news002_market_validation_maps_sunday_event_to_monday(pg_event_ready) -> None:
    ts_code = f"{900000 + (uuid.uuid4().int % 99999):06d}.SZ"
    friday = date(2026, 6, 5)
    sunday_event = datetime(2026, 6, 7, 18, 0)
    quote_rows = [
        (friday, 10.0, 1000.0),
        (date(2026, 6, 8), 10.5, 1100.0),
        (date(2026, 6, 9), 10.8, 1200.0),
        (date(2026, 6, 10), 11.0, 1300.0),
        (date(2026, 6, 11), 11.2, 1400.0),
        (date(2026, 6, 12), 11.4, 1500.0),
        (date(2026, 6, 15), 11.6, 1600.0),
    ]
    try:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO stock_metadata (ts_code, symbol, name, status)
                    VALUES (:ts_code, :symbol, '测试周日消息股', 'L')
                    ON CONFLICT (ts_code) DO UPDATE SET name = EXCLUDED.name, status = EXCLUDED.status
                    """
                ),
                {"ts_code": ts_code, "symbol": ts_code.split(".")[0]},
            )
            for trade_date, close, vol in quote_rows:
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_quotes (ts_code, trade_date, close, vol)
                        VALUES (:ts_code, :trade_date, :close, :vol)
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET close = EXCLUDED.close, vol = EXCLUDED.vol
                        """
                    ),
                    {"ts_code": ts_code, "trade_date": trade_date, "close": close, "vol": vol},
                )

        validation = validate_one_impact(
            {
                "ts_code": ts_code,
                "event_time": sunday_event,
                "impact_direction": "positive",
                "final_confidence": 0.6,
            }
        )

        assert validation["status"] == "validated"
        assert validation["event_session"] == "non_trading"
        assert validation["base_trade_date"] == friday.isoformat()
        assert validation["effective_trade_date"] == "2026-06-08"
        assert validation["horizons"]["T+0"]["trade_date"] == "2026-06-08"
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_event_returns WHERE ts_code = :ts_code"), {"ts_code": ts_code})  # B1-③ 补全(合成码直删·中止安全)
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM stock_metadata WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_news002_market_validation_maps_after_close_event_to_next_trade_date(pg_event_ready) -> None:
    ts_code = f"{900000 + (uuid.uuid4().int % 99999):06d}.SZ"
    event_day = date(2026, 6, 5)
    after_close_event = datetime(2026, 6, 5, 20, 0)
    quote_rows = [
        (date(2026, 6, 4), 9.8, 900.0),
        (event_day, 10.0, 1000.0),
        (date(2026, 6, 8), 10.5, 1100.0),
        (date(2026, 6, 9), 10.8, 1200.0),
        (date(2026, 6, 10), 11.0, 1300.0),
        (date(2026, 6, 11), 11.2, 1400.0),
        (date(2026, 6, 12), 11.4, 1500.0),
        (date(2026, 6, 15), 11.6, 1600.0),
    ]
    try:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO stock_metadata (ts_code, symbol, name, status)
                    VALUES (:ts_code, :symbol, '测试盘后事件股', 'L')
                    ON CONFLICT (ts_code) DO UPDATE SET name = EXCLUDED.name, status = EXCLUDED.status
                    """
                ),
                {"ts_code": ts_code, "symbol": ts_code.split(".")[0]},
            )
            for trade_date, close, vol in quote_rows:
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_quotes (ts_code, trade_date, close, vol)
                        VALUES (:ts_code, :trade_date, :close, :vol)
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET close = EXCLUDED.close, vol = EXCLUDED.vol
                        """
                    ),
                    {"ts_code": ts_code, "trade_date": trade_date, "close": close, "vol": vol},
                )

        validation = validate_one_impact(
            {
                "ts_code": ts_code,
                "event_time": after_close_event,
                "impact_direction": "positive",
                "final_confidence": 0.6,
            }
        )

        assert validation["status"] == "validated"
        assert validation["event_session"] == "after_close"
        assert validation["reaction_window_policy"] == "after_close_to_next_trade_date"
        assert validation["base_trade_date"] == event_day.isoformat()
        assert validation["effective_trade_date"] == "2026-06-08"
        assert validation["horizons"]["T+0"]["return_pct"] == pytest.approx(5.0)
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_event_returns WHERE ts_code = :ts_code"), {"ts_code": ts_code})  # B1-③ 补全(合成码直删·中止安全)
            session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})
            session.execute(text("DELETE FROM stock_metadata WHERE ts_code = :ts_code"), {"ts_code": ts_code})


def test_news002_market_validation_skips_unsupported_stock_mapping(pg_event_ready) -> None:
    suffix = uuid.uuid4().hex[:8]
    event_id = f"evt-skip-{suffix}"
    ts_code = "01777.SZ"
    event_time = datetime(2026, 6, 1, 9, 30)
    try:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO event_records (
                        event_id, event_title, event_summary, event_type,
                        polarity, event_time, final_confidence
                    )
                    VALUES (
                        :event_id, '港股式代码误映射', '用于验证不可验证股票映射会落库 skipped',
                        'stock_event', 'neutral', :event_time, 0.600
                    )
                    """
                ),
                {"event_id": event_id, "event_time": event_time},
            )
            session.execute(
                text(
                    """
                    INSERT INTO event_stock_impacts (
                        event_id, ts_code, stock_name, impact_direction,
                        impact_level, mapping_confidence, final_confidence
                    )
                    VALUES (
                        :event_id, :ts_code, '非A股误映射', 'neutral',
                        'LOW', 0.400, 0.400
                    )
                    """
                ),
                {"event_id": event_id, "ts_code": ts_code},
            )

        result = validate_event_impacts(limit=1, force=True)

        with session_scope() as session:
            status = session.execute(
                text(
                    """
                    SELECT market_validation->>'status'
                    FROM event_stock_impacts
                    WHERE event_id = :event_id AND ts_code = :ts_code
                    """
                ),
                {"event_id": event_id, "ts_code": ts_code},
            ).scalar_one()

        assert result["skipped"] == 1
        assert status == "skipped"
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM ts_event_returns WHERE event_id = :event_id"), {"event_id": event_id})  # B1-③ 补全
            session.execute(text("DELETE FROM event_stock_impacts WHERE event_id = :event_id"), {"event_id": event_id})
            session.execute(text("DELETE FROM event_records WHERE event_id = :event_id"), {"event_id": event_id})


def test_news002_new_news_extraction_writes_and_deletes_postgres_event(pg_event_ready) -> None:
    marker = f"news002_event_{uuid.uuid4().hex[:10]}"
    result = save_news_item(
        NewsItem(
            title=f"{marker} 订单增长",
            summary="测试订单增长 利好 000001.SZ",
            content="测试订单增长 利好 000001.SZ",
            source=marker,
            url=f"https://example.test/{marker}",
            published_at=datetime.now(),
            related_ts_codes="000001.SZ",
            related_industries="银行",
            sentiment="POSITIVE",
            impact_level="HIGH",
            news_type="stock",
            source_type="test",
            language="zh",
            country="CN",
            source_confidence=0.8,
        ),
        dedup_similarity=False,
    )
    news_id = int(result["news"]["id"])
    try:
        with session_scope() as session:
            article = session.execute(
                text("SELECT id FROM news_articles WHERE id = :news_id OR legacy_news_id = :news_id"),
                {"news_id": news_id},
            ).mappings().one()
            event_id = session.execute(
                text("SELECT event_id FROM event_source_links WHERE news_id = :news_id LIMIT 1"),
                {"news_id": article["id"]},
            ).scalar_one_or_none()
            event_count = int(
                session.execute(
                    text("SELECT COUNT(*) FROM event_records WHERE event_id = :event_id"),
                    {"event_id": event_id},
                ).scalar_one()
            )

        assert result["event_result"]["events"]["created"] == 1
        assert event_id
        assert event_count == 1
        listed = list_news(limit=5, source=marker)
        assert listed
        assert listed[0]["postgres_news_id"] == article["id"]
        assert listed[0]["title"].startswith(marker)

        retract_news_item(news_id, reason="test cleanup")
        with session_scope() as session:
            remaining = int(
                session.execute(
                    text("SELECT COUNT(*) FROM event_records WHERE event_id = :event_id"),
                    {"event_id": event_id},
                ).scalar_one()
            )
        assert remaining == 0
    finally:
        with session_scope() as session:
            event_ids = [
                str(row[0])
                for row in session.execute(
                    text(
                        """
                        SELECT DISTINCT l.event_id
                        FROM event_source_links l
                        JOIN news_articles a ON a.id = l.news_id
                        WHERE a.source = :source
                        UNION
                        SELECT event_id FROM event_records WHERE event_title LIKE :marker_pat
                        """
                    ),
                    {"source": marker, "marker_pat": marker + "%"},
                ).all()
                if row[0]
            ]
            if event_ids:
                session.execute(text("DELETE FROM ts_event_returns WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})  # B1-③ 补全
                session.execute(text("DELETE FROM event_stock_impacts WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_entities WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_source_links WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_records WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})


def test_news002_save_news_writes_postgres_without_duckdb_shadow(pg_event_ready) -> None:
    marker = f"news002_noshadow_{uuid.uuid4().hex[:10]}"
    result = None
    try:
        result = save_news_item(
            NewsItem(
                title=f"{marker} PG 原生写入",
                summary="PG 原生写入 000001.SZ",
                content="PG 原生写入 利好 000001.SZ 银行",
                source=marker,
                url=f"https://example.test/{marker}",
                published_at=datetime.now(),
                related_ts_codes="000001.SZ",
                related_industries="银行",
                sentiment="POSITIVE",
                impact_level="HIGH",
                news_type="stock",
                source_type="test",
                language="zh",
                country="CN",
                source_confidence=0.8,
            ),
            dedup_similarity=False,
        )
        pg_news_id = int(result["news"]["postgres_news_id"])
        with session_scope() as session:
            counts = session.execute(
                text(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM news_articles WHERE id = :news_id) AS articles,
                        (SELECT COUNT(*) FROM news_stock_links WHERE news_id = :news_id) AS stock_links,
                        (SELECT COUNT(*) FROM news_article_versions WHERE news_id = :news_id) AS versions,
                        (SELECT COUNT(*) FROM news_source_links WHERE news_id = :news_id) AS source_links
                    """
                ),
                {"news_id": pg_news_id},
            ).mappings().one()

        assert result["inserted"] is True
        assert counts["articles"] == 1
        assert counts["stock_links"] >= 1
        assert counts["versions"] >= 1
        assert counts["source_links"] >= 1
    finally:
        if result and result.get("news"):
            retract_news_item(int(result["news"]["id"]), reason="test cleanup")
        with session_scope() as session:
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})


def test_news002_light_write_mode_keeps_raw_article_and_explicit_stock_link(pg_event_ready) -> None:
    marker = f"news002_light_{uuid.uuid4().hex[:10]}"
    result = None
    try:
        result = save_news_item(
            NewsItem(
                title=f"{marker} 轻量历史回补",
                summary="轻量历史回补 000001.SZ",
                content="轻量历史回补 000001.SZ",
                source=marker,
                url=f"https://example.test/{marker}",
                published_at=datetime.now(),
                related_ts_codes="000001.SZ",
                related_industries="银行",
                sentiment="NEUTRAL",
                impact_level="LOW",
                news_type="stock",
                source_type="test",
                language="zh",
                country="CN",
                source_confidence=0.8,
            ),
            dedup_similarity=False,
            process_downstream=False,
            write_mode="light",
        )
        pg_news_id = int(result["news"]["postgres_news_id"])
        with session_scope() as session:
            counts = session.execute(
                text(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM news_articles WHERE id = :news_id) AS articles,
                        (SELECT COUNT(*) FROM news_stock_links WHERE news_id = :news_id AND ts_code = '000001.SZ') AS stock_links,
                        (SELECT COUNT(*) FROM news_industry_links WHERE news_id = :news_id AND industry_name = '银行') AS industry_links,
                        (SELECT COUNT(*) FROM news_source_links WHERE news_id = :news_id) AS source_links,
                        (SELECT COUNT(*) FROM news_article_versions WHERE news_id = :news_id) AS versions,
                        (SELECT COUNT(*) FROM event_source_links WHERE news_id = :news_id) AS event_links
                    """
                ),
                {"news_id": pg_news_id},
            ).mappings().one()
            link = session.execute(
                text(
                    """
                    SELECT match_method, confidence
                    FROM news_stock_links
                    WHERE news_id = :news_id AND ts_code = '000001.SZ'
                    """
                ),
                {"news_id": pg_news_id},
            ).mappings().one()

        assert result["inserted"] is True
        assert counts["articles"] == 1
        assert counts["stock_links"] == 1
        assert counts["industry_links"] == 1
        assert counts["source_links"] == 1
        assert counts["versions"] == 0
        assert counts["event_links"] == 0
        assert link["match_method"] == "provider_ts_code"
        assert float(link["confidence"]) >= 0.98
    finally:
        if result and result.get("news"):
            retract_news_item(int(result["news"]["id"]), reason="test cleanup")
        with session_scope() as session:
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})


def test_news002_postprocess_backfill_restores_deferred_news_derivatives(pg_event_ready) -> None:
    marker = f"news002_postprocess_{uuid.uuid4().hex[:10]}"
    result = None
    asset_ids: list[int] = []
    try:
        result = save_news_item(
            NewsItem(
                title=f"{marker} 后处理补齐",
                summary="后处理补齐 000001.SZ",
                content="后处理补齐新闻全文 000001.SZ 银行",
                source=marker,
                url=f"https://example.test/{marker}",
                published_at=datetime.now(),
                related_ts_codes="000001.SZ",
                related_industries="银行",
                sentiment="NEUTRAL",
                impact_level="LOW",
                news_type="stock",
                source_type="test",
                language="zh",
                country="CN",
                source_confidence=0.8,
            ),
            dedup_similarity=False,
            process_downstream=False,
            write_mode="light",
        )
        pg_news_id = int(result["news"]["postgres_news_id"])
        with session_scope() as session:
            before = session.execute(
                text(
                    """
                    SELECT
                        search_vector IS NOT NULL AS has_search_vector,
                        (SELECT COUNT(*) FROM news_article_versions WHERE news_id = :news_id) AS versions,
                        (SELECT COUNT(*) FROM news_object_refs WHERE news_id = :news_id) AS object_refs
                    FROM news_articles
                    WHERE id = :news_id
                    """
                ),
                {"news_id": pg_news_id},
            ).mappings().one()

        post = backfill_news_postprocess(limit=10, object_limit=10, sources=[marker])

        with session_scope() as session:
            after = session.execute(
                text(
                    """
                    SELECT
                        search_vector IS NOT NULL AS has_search_vector,
                        (SELECT COUNT(*) FROM news_article_versions WHERE news_id = :news_id) AS versions,
                        (SELECT COUNT(*) FROM news_source_links WHERE news_id = :news_id) AS source_links,
                        (SELECT COUNT(*) FROM news_object_refs WHERE news_id = :news_id AND object_type = 'raw_json') AS raw_refs,
                        (SELECT COUNT(*) FROM news_object_refs WHERE news_id = :news_id AND object_type = 'web_snapshot') AS web_refs
                    FROM news_articles
                    WHERE id = :news_id
                    """
                ),
                {"news_id": pg_news_id},
            ).mappings().one()
            asset_ids = [
                int(row[0])
                for row in session.execute(
                    text("SELECT asset_id FROM news_object_refs WHERE news_id = :news_id AND asset_id IS NOT NULL"),
                    {"news_id": pg_news_id},
                ).all()
            ]

        assert before["has_search_vector"] is False
        assert before["versions"] == 0
        assert before["object_refs"] == 0
        assert post["results"]["search_vectors"]["updated"] >= 1
        assert post["results"]["versions_sources"]["processed"] >= 1
        assert post["results"]["object_refs"]["processed"] >= 1
        assert after["has_search_vector"] is True
        assert after["versions"] >= 1
        assert after["source_links"] >= 1
        assert after["raw_refs"] >= 1
        assert after["web_refs"] >= 1
    finally:
        if result and result.get("news"):
            retract_news_item(int(result["news"]["id"]), reason="test cleanup")
        with session_scope() as session:
            if asset_ids:
                session.execute(text("DELETE FROM news_object_refs WHERE asset_id = ANY(:asset_ids)"), {"asset_ids": asset_ids})
                session.execute(text("DELETE FROM object_assets WHERE id = ANY(:asset_ids)"), {"asset_ids": asset_ids})
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})


def test_news003_postprocess_backfill_loops_until_backlog_empty(pg_event_ready) -> None:
    marker = f"news003_postprocess_{uuid.uuid4().hex[:10]}"
    results: list[dict] = []
    asset_ids: list[int] = []
    try:
        for idx in range(3):
            results.append(
                save_news_item(
                    NewsItem(
                        title=f"{marker} 循环补齐 {idx}",
                        summary=f"循环补齐 000001.SZ {idx}",
                        content=f"循环补齐新闻全文 000001.SZ 银行 {idx}",
                        source=marker,
                        url=f"https://example.test/{marker}/{idx}",
                        published_at=datetime.now(),
                        related_ts_codes="000001.SZ",
                        related_industries="银行",
                        sentiment="NEUTRAL",
                        impact_level="LOW",
                        news_type="stock",
                        source_type="test",
                        language="zh",
                        country="CN",
                        source_confidence=0.8,
                    ),
                    dedup_similarity=False,
                    process_downstream=False,
                    write_mode="light",
                )
            )

        post = backfill_news_postprocess(limit=1, object_limit=1, sources=[marker], max_rounds=10)

        assert post["backlog_before"]["search_vectors"] >= 3
        assert post["backlog_before"]["versions_sources"] >= 3
        assert post["backlog_before"]["object_refs"] >= 3
        assert post["backlog_after"]["search_vectors"] == 0
        assert post["backlog_after"]["versions_sources"] == 0
        assert post["backlog_after"]["object_refs"] == 0
        assert post["results"]["search_vectors"]["updated"] >= 3
        assert post["results"]["search_vectors"]["rounds"] >= 3
        assert post["results"]["versions_sources"]["processed"] >= 3
        assert post["results"]["object_refs"]["processed"] >= 3

        with session_scope() as session:
            asset_ids = [
                int(row[0])
                for row in session.execute(
                    text(
                        """
                        SELECT r.asset_id
                        FROM news_articles n
                        JOIN news_object_refs r ON r.news_id = n.id
                        WHERE n.source = :source AND r.asset_id IS NOT NULL
                        """
                    ),
                    {"source": marker},
                ).all()
            ]
    finally:
        for result in results:
            if result and result.get("news"):
                retract_news_item(int(result["news"]["id"]), reason="test cleanup")
        with session_scope() as session:
            if asset_ids:
                session.execute(text("DELETE FROM news_object_refs WHERE asset_id = ANY(:asset_ids)"), {"asset_ids": asset_ids})
                session.execute(text("DELETE FROM object_assets WHERE id = ANY(:asset_ids)"), {"asset_ids": asset_ids})
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})


def test_news003_postprocess_backfill_skips_empty_stages(pg_event_ready) -> None:
    marker = f"news003_empty_postprocess_{uuid.uuid4().hex[:10]}"

    post = backfill_news_postprocess(limit=1, object_limit=1, sources=[marker], max_rounds=10)

    assert post["backlog_before"]["total"] == 0
    assert post["backlog_after"]["total"] == 0
    assert post["results"]["search_vectors"]["skipped"] is True
    assert post["results"]["versions_sources"]["skipped"] is True
    assert post["results"]["object_refs"]["skipped"] is True
    assert post["results"]["search_vectors"]["stopped_reason"] == "backlog_empty_before_start"
    assert post["results"]["versions_sources"]["rounds"] == 0
    assert post["results"]["object_refs"]["rounds"] == 0


def test_news002_historical_signal_recovery_reads_postgres_news(pg_event_ready) -> None:
    marker = f"news002_hist_{uuid.uuid4().hex[:10]}"
    result = None
    try:
        result = save_news_item(
            NewsItem(
                title=f"{marker} 历史资金信号恢复",
                summary="历史信号恢复 000001.SZ",
                content="历史信号恢复 主力资金净流入 000001.SZ 银行",
                source=marker,
                url=f"https://example.test/{marker}",
                published_at=datetime.now(),
                related_ts_codes="000001.SZ",
                related_industries="银行",
                sentiment="POSITIVE",
                impact_level="HIGH",
                news_type="stock",
                source_type="test",
                language="zh",
                country="CN",
                source_confidence=0.8,
            ),
            dedup_similarity=False,
        )
        recovered = _recover_existing_signal_events(sources=[marker], days=7, limit=5)

        assert result["inserted"] is True
        assert recovered["news_considered"] >= 1
        assert recovered["events_skipped"] >= 1
        assert recovered["event_ids"]
    finally:
        if result and result.get("news"):
            retract_news_item(int(result["news"]["id"]), reason="test cleanup")
        with session_scope() as session:
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})


def test_news002_save_news_uses_postgres_for_duplicate_detection(pg_event_ready) -> None:
    marker = f"news002_pgdup_{uuid.uuid4().hex[:10]}"
    item = NewsItem(
        title=f"{marker} 重复判定",
        summary="PG 重复判定 000001.SZ",
        content="PG 重复判定 000001.SZ",
        source=marker,
        url=f"https://example.test/{marker}",
        published_at=datetime.now(),
        related_ts_codes="000001.SZ",
        related_industries="银行",
        sentiment="NEUTRAL",
        impact_level="LOW",
        news_type="stock",
        source_type="test",
        language="zh",
        country="CN",
        source_confidence=0.7,
    )
    first = save_news_item(item, dedup_similarity=False)
    news_id = int(first["news"]["id"])
    try:
        second = save_news_item(item, dedup_similarity=False)

        assert first["inserted"] is True
        assert second["inserted"] is False
        assert second["reason"] == "url_hash_duplicate"
        assert second["news"]["postgres_news_id"]
    finally:
        with session_scope() as session:
            event_ids = [
                str(row[0])
                for row in session.execute(
                    text(
                        """
                        SELECT DISTINCT l.event_id
                        FROM event_source_links l
                        JOIN news_articles a ON a.id = l.news_id
                        WHERE a.source = :source
                        UNION
                        SELECT event_id FROM event_records WHERE event_title LIKE :marker_pat
                        """
                    ),
                    {"source": marker, "marker_pat": marker + "%"},
                ).all()
                if row[0]
            ]
            if event_ids:
                session.execute(text("DELETE FROM ts_event_returns WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})  # B1-③ 补全
                session.execute(text("DELETE FROM event_stock_impacts WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_entities WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_source_links WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
                session.execute(text("DELETE FROM event_records WHERE event_id = ANY(:event_ids)"), {"event_ids": event_ids})
            session.execute(text("DELETE FROM news_articles WHERE source = :source"), {"source": marker})


def test_news002_announcement_insights_query_postgres(pg_event_ready) -> None:
    with session_scope() as session:
        ts_code = session.execute(
            text(
                """
                SELECT ts_code
                FROM announcement_insights
                WHERE ts_code IS NOT NULL
                ORDER BY parsed_at DESC NULLS LAST
                LIMIT 1
                """
            )
        ).scalar_one_or_none()
    if not ts_code:
        pytest.skip("announcement_insights not migrated")

    rows = list_announcement_insights(str(ts_code), limit=3)

    assert rows
    assert rows[0]["ts_code"] == ts_code
    assert isinstance(rows[0]["key_points"], list)
    assert isinstance(rows[0]["metrics"], dict)


def test_news002_announcement_backfill_reads_and_writes_postgres(pg_event_ready) -> None:
    marker = f"news002_ann_{uuid.uuid4().hex[:10]}"
    ts_code = "654321.SZ"
    with session_scope() as session:
        news_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO news_articles (
                        title, summary, content, source, url, published_at,
                        news_type, source_type, source_status, revision
                    )
                    VALUES (
                        :title, :summary, :content, 'cninfo',
                        :url, now(), 'stock', 'official_announcement',
                        'ACTIVE', 1
                    )
                    RETURNING id
                    """
                ),
                {
                    "title": f"{marker} 利润分配公告",
                    "summary": f"{marker} 测试股份 利润分配 每10股派发1.00元",
                    "content": "利润分配 分红 2026年6月8日 每10股派发1.00元",
                    "url": f"https://example.test/{marker}",
                },
            ).scalar_one()
        )
        session.execute(
            text(
                """
                INSERT INTO news_stock_links (
                    news_id, ts_code, stock_name, relation_type,
                    match_method, confidence, source, metadata
                )
                VALUES (
                    :news_id, :ts_code, :stock_name, 'mentioned',
                    'test', 0.95, 'cninfo', '{"source":"test"}'::jsonb
                )
                """
            ),
            {"news_id": news_id, "ts_code": ts_code, "stock_name": f"{marker}股份"},
        )
    try:
        result = backfill_announcement_insights(ts_code=ts_code, limit=5)
        rows = list_announcement_insights(ts_code, limit=3)

        assert result["parsed"] >= 1
        assert rows
        assert rows[0]["news_id"] == news_id
        assert rows[0]["announcement_type"] in {"dividend", "earnings"}
        assert isinstance(rows[0]["key_points"], list)
        assert any("分红" in str(item) for item in rows[0]["key_points"])
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM announcement_insights WHERE news_id = :news_id"), {"news_id": news_id})
            session.execute(text("DELETE FROM news_articles WHERE id = :news_id"), {"news_id": news_id})


def test_news002_announcement_backfill_light_only_uses_metadata_insight(pg_event_ready, monkeypatch) -> None:
    marker = f"news002_ann_light_{uuid.uuid4().hex[:10]}"
    ts_code = "654322.SZ"

    def fail_download(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("light-only backfill should not download PDF")

    monkeypatch.setattr("src.services.ops.announcement_parser_service.download_cninfo_pdf", fail_download)
    with session_scope() as session:
        news_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO news_articles (
                        title, summary, content, source, url, published_at,
                        news_type, source_type, source_status, revision
                    )
                    VALUES (
                        :title, :summary, :content, 'cninfo',
                        :url, now(), 'stock', 'official_announcement',
                        'ACTIVE', 1
                    )
                    RETURNING id
                    """
                ),
                {
                    "title": f"{marker} 重大资产重组公告",
                    "summary": f"{marker} 测试股份 重大资产重组 金额10亿元",
                    "content": "重大资产重组 发行股份购买资产 2026年6月8日",
                    "url": "http://static.cninfo.com.cn/finalpage/light-only.pdf",
                },
            ).scalar_one()
        )
        session.execute(
            text(
                """
                INSERT INTO news_stock_links (
                    news_id, ts_code, stock_name, relation_type,
                    match_method, confidence, source, metadata
                )
                VALUES (
                    :news_id, :ts_code, :stock_name, 'mentioned',
                    'test', 0.95, 'cninfo', '{"source":"test"}'::jsonb
                )
                """
            ),
            {"news_id": news_id, "ts_code": ts_code, "stock_name": f"{marker}股份"},
        )
    try:
        result = backfill_announcement_insights(
            ts_code=ts_code,
            limit=5,
            parse_mode="light",
            full_pdf_policy="none",
        )
        rows = list_announcement_insights(ts_code, limit=3)

        assert result["parsed"] >= 1
        assert rows[0]["news_id"] == news_id
        assert rows[0]["metrics"]["parse_depth"] == "light"
        assert rows[0]["metrics"]["parse_status"] == "metadata_only"
        assert rows[0]["metrics"]["value_score"] >= 70
    finally:
        with session_scope() as session:
            session.execute(text("DELETE FROM announcement_insights WHERE news_id = :news_id"), {"news_id": news_id})
            session.execute(text("DELETE FROM news_articles WHERE id = :news_id"), {"news_id": news_id})


def test_announcement_light_first_scores_without_pdf_download(monkeypatch) -> None:
    def fail_download(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("light-first low-value announcement should not download PDF")

    monkeypatch.setattr("src.services.ops.announcement_parser_service.download_cninfo_pdf", fail_download)
    low = parse_announcement(
        {
            "id": 1,
            "source": "cninfo",
            "title": "关于召开2025年第一次临时股东大会的通知",
            "summary": "会议通知",
            "content": "召开股东大会",
            "url": "http://static.cninfo.com.cn/finalpage/test.pdf",
            "published_at": datetime(2024, 1, 1),
            "related_ts_codes": "000001.SZ",
        },
        parse_mode="light_first",
        full_pdf_policy="high_value_only",
        min_full_score=70,
    )
    assert low["metrics"]["parse_depth"] == "light"
    assert low["metrics"]["parse_status"] == "metadata_only"
    assert low["metrics"]["value_tier"] == "low"

    high = parse_announcement(
        {
            "id": 2,
            "source": "cninfo",
            "title": "关于重大资产重组暨发行股份购买资产的公告",
            "summary": "重大资产重组 金额 10亿元",
            "content": "重大资产重组 发行股份购买资产",
            "url": "https://example.test/no-pdf",
            "published_at": datetime.now(),
            "related_ts_codes": "000001.SZ",
        },
        parse_mode="light_first",
        full_pdf_policy="high_value_only",
        min_full_score=70,
    )
    assert high["metrics"]["parse_depth"] == "full"
    assert high["metrics"]["value_tier"] == "high"
    assert high["metrics"]["value_score"] >= 70


def test_news002_event_api_and_stock_workflow_use_pg_services() -> None:
    route_source = Path("src/api/news_event_routes.py").read_text(encoding="utf-8")
    workflow_source = Path("src/workflows/stock_analysis_workflow.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/workflows/stock_analysis").glob("*.py")))
    factor_source = Path("src/services/event/event_factor_service.py").read_text(encoding="utf-8")
    validator_source = Path("src/services/market/market_validator_service.py").read_text(encoding="utf-8")
    event_workflow_source = Path("src/workflows/event_driven_news_workflow.py").read_text(encoding="utf-8")
    quality_source = Path("src/services/stock/stock_data_quality_service.py").read_text(encoding="utf-8")

    assert "list_event_impacts_pg" in route_source
    assert "get_connection" not in route_source
    assert "fetch_all_dict" not in route_source
    assert "news_events" not in route_source
    assert "FROM events e" not in route_source
    assert "event_a_share_impacts" not in route_source
    assert "list_event_impacts(" in workflow_source
    assert "ts_code=ts_code" in workflow_source
    assert "window_start=event_window_start" in workflow_source
    assert "FROM event_a_share_impacts i" not in workflow_source
    assert "FROM announcement_insights" not in workflow_source
    assert "list_event_impacts_for_factor_stats" in factor_source
    assert "load_candidate_event_impacts" in validator_source
    assert "update_event_market_validation" in validator_source
    query_source = Path("src/services/event_query_service.py").read_text(encoding="utf-8")
    assert "WHEN 'pending' THEN 0" in query_source
    assert "WHEN 'partial' THEN 3" in query_source
    assert "COALESCE(e.event_time, i.created_at) ASC" in query_source
    assert "list_events_by_ids" in event_workflow_source
    assert "migrate_event_graph" not in event_workflow_source
    assert "news_articles/news_stock_links" in quality_source
    assert "event_stock_impacts" in quality_source
