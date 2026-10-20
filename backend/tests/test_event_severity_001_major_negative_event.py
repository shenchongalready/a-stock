from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services import alert_rule_service


def test_event_severity_unknown_level_is_low_weight_fail_safe(monkeypatch) -> None:
    now = datetime(2026, 6, 16, 15, 0, 0)

    monkeypatch.setattr(alert_rule_service, "_impact_table_name", lambda: "event_stock_impacts")
    monkeypatch.setattr(alert_rule_service, "_event_record_table_name", lambda: "event_records")
    monkeypatch.setattr(
        alert_rule_service,
        "_major_negative_event_rows",
        lambda *_args, **_kwargs: [
            {
                "impact_id": 1,
                "event_id": "unknown-level",
                "ts_code": "000001.SZ",
                "stock_name": "平安银行",
                "impact_direction": "negative",
                "impact_level": "MYSTERY",
                "final_confidence": Decimal("1.0"),
                "event_title": "未知等级负面事件",
                "event_level": "L2",
                "event_type": "pytest",
                "event_time": now,
            }
        ],
    )
    monkeypatch.setattr(alert_rule_service, "_load_event_citations", lambda _event_ids: {})

    result = alert_rule_service._evaluate_major_negative_event_rule(
        {
            "id": 1,
            "user_id": 7,
            "ts_code": "000001.SZ",
            "rule_type": "MAJOR_NEGATIVE_EVENT",
            "threshold_value": Decimal("0.6"),
            "params": {},
        },
        now=now,
    )

    assert result["hit"] is False
    candidate = result["evidence"]["candidates"][0]
    assert candidate["level_weight"] == "0.3"
    assert candidate["severity_score"] == "0.30"
    assert result["evidence"]["calibration"]["unknown_level_policy"] == "LOW/0.3 fail-safe"


def test_event_severity_path_has_no_llm_dependency() -> None:
    source = Path("src/services/alert_rule_service.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/alert_rule").glob("*.py")))
    severity_block = source[
        source.index("def _evaluate_major_negative_event_rule") : source.index("def _evaluate_rule_condition")
    ]
    assert "llm" not in severity_block.lower()
    assert "LLM" not in severity_block


@pytest.mark.integration
def test_event_severity_major_negative_event_triggers_with_evidence_and_citations() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"postgres unavailable: {health}")

    marker = uuid4().hex
    user_id = 930001
    account_id = 930101
    ts_code = "EVT001.SZ"
    event_id = f"evtsev-hit-{marker}"
    now = datetime(2026, 6, 16, 15, 0, 0)

    _cleanup_event_severity(marker, user_id)
    try:
        news_id = _insert_event_fixture(
            marker=marker,
            event_id=event_id,
            ts_code=ts_code,
            impact_direction="negative",
            impact_level="DIRECT",
            final_confidence=Decimal("0.80"),
            event_time=now - timedelta(days=1),
        )
        rule = alert_rule_service.create_alert_rule(
            user_id,
            {
                "account_id": account_id,
                "ts_code": ts_code,
                "stock_name": "事件测试股",
                "rule_type": "MAJOR_NEGATIVE_EVENT",
                "status": "ACTIVE",
                "params": {"severity_threshold": 0.6, "lookback_days": 5},
            },
        )

        assert rule["status"] == "ACTIVE"
        assert rule["evaluation_status"] == "WIRED"

        result = alert_rule_service.evaluate_alert_rule(rule, now=now)
        queue = alert_rule_service.list_action_queue(user_id, status="PENDING")
        triggers = alert_rule_service.list_alert_triggers(user_id, int(rule["id"]))

        assert result["triggered"] is True
        assert result["evaluation_status"] == "WIRED"
        assert result["notify_status"] == "SKIPPED"
        assert result["evidence"]["metric"] == "major_negative_event_severity"
        assert result["evidence"]["matched_event"]["event_id"] == event_id
        assert Decimal(result["evidence"]["matched_event"]["severity_score"]) == Decimal("0.8")
        assert result["trigger"]["snapshot"]["evaluation"]["matched_event"]["event_id"] == event_id
        assert result["trigger"]["snapshot"]["evaluation"]["matched_event"]["citations"][0]["news_id"] == news_id
        assert result["action"]["payload"]["evaluation"]["matched_event"]["event_title"].startswith("EVENT-SEVERITY hit")
        assert queue["total"] == 1
        assert queue["rows"][0]["source_id"] == result["trigger"]["id"]
        assert triggers["total"] == 1
    finally:
        _cleanup_event_severity(marker, user_id)


@pytest.mark.integration
def test_event_severity_major_negative_event_non_hits_do_not_trigger() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"postgres unavailable: {health}")

    marker = uuid4().hex
    user_id = 930002
    account_id = 930102
    now = datetime(2026, 6, 16, 15, 0, 0)
    cases = [
        ("EVTLOW.SZ", "low", "negative", "WEAK", Decimal("0.90"), now - timedelta(days=1)),
        ("EVTPOS.SZ", "positive", "positive", "DIRECT", Decimal("0.95"), now - timedelta(days=1)),
        ("EVTOLD.SZ", "old", "negative", "DIRECT", Decimal("0.95"), now - timedelta(days=9)),
    ]

    _cleanup_event_severity(marker, user_id)
    try:
        for ts_code, label, direction, level, confidence, event_time in cases:
            _insert_event_fixture(
                marker=marker,
                event_id=f"evtsev-{label}-{marker}",
                ts_code=ts_code,
                impact_direction=direction,
                impact_level=level,
                final_confidence=confidence,
                event_time=event_time,
            )
            rule = alert_rule_service.create_alert_rule(
                user_id,
                {
                    "account_id": account_id,
                    "ts_code": ts_code,
                    "stock_name": "事件测试股",
                    "rule_type": "MAJOR_NEGATIVE_EVENT",
                    "status": "ACTIVE",
                    "params": {"severity_threshold": 0.6, "lookback_days": 5},
                },
            )
            result = alert_rule_service.evaluate_alert_rule(rule, now=now)
            assert rule["status"] == "ACTIVE"
            assert rule["evaluation_status"] == "WIRED"
            assert result["triggered"] is False

        queue = alert_rule_service.list_action_queue(user_id, status="PENDING")
        assert queue["total"] == 0
    finally:
        _cleanup_event_severity(marker, user_id)


def _insert_event_fixture(
    *,
    marker: str,
    event_id: str,
    ts_code: str,
    impact_direction: str,
    impact_level: str,
    final_confidence: Decimal,
    event_time: datetime,
) -> int:
    with session_scope() as session:
        news_id = session.execute(
            text(
                """
                INSERT INTO news_articles (
                    title, summary, content, source, url, url_hash,
                    published_at, news_type, created_at, updated_at
                )
                VALUES (
                    :title, 'severity summary', 'severity content', 'event_severity_pytest',
                    :url, :url_hash, :event_time, 'global', now(), now()
                )
                RETURNING id
                """
            ),
            {
                "title": f"EVENT-SEVERITY hit {marker}",
                "url": f"https://example.test/event-severity/{marker}/{event_id}",
                "url_hash": f"event-severity-{marker}-{event_id}",
                "event_time": event_time,
            },
        ).scalar_one()
        session.execute(
            text(
                """
                INSERT INTO event_records (
                    event_id, event_title, event_summary, event_type, event_level,
                    event_time, event_confidence, final_confidence, affected_topics,
                    affected_industries, confidence_breakdown, metadata,
                    created_at, updated_at
                )
                VALUES (
                    :event_id, :event_title, 'severity event summary', 'pytest_severity', 'HIGH',
                    :event_time, 0.900, :final_confidence, CAST('[]' AS jsonb),
                    CAST('[]' AS jsonb), CAST('{}' AS jsonb), CAST(:metadata AS jsonb),
                    now(), now()
                )
                """
            ),
            {
                "event_id": event_id,
                "event_title": f"EVENT-SEVERITY hit {marker}",
                "event_time": event_time,
                "final_confidence": final_confidence,
                "metadata": f'{{"marker":"{marker}"}}',
            },
        )
        session.execute(
            text(
                """
                INSERT INTO event_source_links (
                    event_id, news_id, legacy_news_id, source_role,
                    similarity_score, source, source_type, metadata, created_at
                )
                VALUES (
                    :event_id, :news_id, :news_id, 'primary',
                    0.950, 'event_severity_pytest', 'news', CAST('{}' AS jsonb), now()
                )
                """
            ),
            {"event_id": event_id, "news_id": news_id},
        )
        session.execute(
            text(
                """
                INSERT INTO event_stock_impacts (
                    event_id, ts_code, stock_name, impact_direction, impact_level,
                    impact_path, mapping_confidence, final_confidence,
                    market_validation, reasoning, risks, metadata,
                    created_at, updated_at
                )
                VALUES (
                    :event_id, :ts_code, '事件测试股', :impact_direction, :impact_level,
                    'fixture path', 0.900, :final_confidence,
                    CAST('{}' AS jsonb), 'fixture reasoning', 'fixture risks',
                    CAST(:metadata AS jsonb), now(), now()
                )
                """
            ),
            {
                "event_id": event_id,
                "ts_code": ts_code,
                "impact_direction": impact_direction,
                "impact_level": impact_level,
                "final_confidence": final_confidence,
                "metadata": f'{{"marker":"{marker}"}}',
            },
        )
        return int(news_id)


def _cleanup_event_severity(marker: str, user_id: int) -> None:
    with session_scope() as session:
        rule_ids = session.execute(
            text("SELECT id FROM alert_rules WHERE user_id = :user_id"),
            {"user_id": user_id},
        ).scalars().all()
        if rule_ids:
            session.execute(text("DELETE FROM action_queue WHERE user_id = :user_id"), {"user_id": user_id})
            session.execute(text("DELETE FROM alert_triggers WHERE rule_id = ANY(:rule_ids)"), {"rule_ids": list(rule_ids)})
            session.execute(text("DELETE FROM alert_rules WHERE id = ANY(:rule_ids)"), {"rule_ids": list(rule_ids)})
        event_ids = session.execute(
            text("SELECT event_id FROM event_records WHERE metadata ->> 'marker' = :marker"),
            {"marker": marker},
        ).scalars().all()
        if event_ids:
            session.execute(text("DELETE FROM event_stock_impacts WHERE event_id = ANY(:event_ids)"), {"event_ids": list(event_ids)})
            session.execute(text("DELETE FROM event_source_links WHERE event_id = ANY(:event_ids)"), {"event_ids": list(event_ids)})
            session.execute(text("DELETE FROM event_records WHERE event_id = ANY(:event_ids)"), {"event_ids": list(event_ids)})
        session.execute(
            text("DELETE FROM news_articles WHERE url_hash LIKE :prefix"),
            {"prefix": f"event-severity-{marker}%"},
        )
