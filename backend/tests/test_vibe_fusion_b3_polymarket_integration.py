from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import text as sql_text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.event.macro_event_probability_service import list_event_probabilities, upsert_event_probability


@pytest.mark.integration
def test_b3_macro_event_probabilities_round_trip_in_postgres():
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"postgres unavailable: {health}")

    market_slug = "b3-integration-polymarket"
    try:
        upsert_event_probability(
            {
                "source": "polymarket",
                "market_slug": market_slug,
                "question": "Will B3 integration pass?",
                "category": "macro",
                "outcome": "YES",
                "probability": "0.73000",
                "volume": "123.45",
                "end_date": date(2026, 12, 31),
                "resolved": False,
                "raw": {"fixture": True},
            }
        )
        payload = list_event_probabilities(category="macro", limit=10)

        assert payload["disclaimer"] == "非投资依据"
        rows = [row for row in payload["rows"] if row["question"] == "Will B3 integration pass?"]
        assert rows == [
            {
                "question": "Will B3 integration pass?",
                "outcome": "YES",
                "probability": 0.73,
                "end_date": date(2026, 12, 31),
                "fetched_at": rows[0]["fetched_at"],
            }
        ]
    finally:
        with session_scope() as session:
            session.execute(
                sql_text("DELETE FROM macro_event_probabilities WHERE market_slug = :market_slug"),
                {"market_slug": market_slug},
            )
