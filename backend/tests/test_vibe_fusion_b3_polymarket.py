from __future__ import annotations

import inspect
from pathlib import Path
from decimal import Decimal

from src.api.router import router
from src.infrastructure import schema
from src.services.event import macro_event_probability_service as service
from src.services.data_sync.task_handlers import known_task_types


ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "alembic/versions/20260616_043_vibe_fusion_macro_event_probabilities.py"


def test_b3_migration_and_schema_match_plan():
    migration = MIGRATION.read_text()
    core_sql = schema.CORE_SCHEMA_SQL

    assert 'revision = "20260616_043"' in migration
    assert 'down_revision = "20260616_042"' in migration
    assert "CREATE TABLE IF NOT EXISTS macro_event_probabilities" in migration
    assert "UNIQUE(source, market_slug, outcome)" in migration
    assert "probability DECIMAL(6,5)" in migration
    assert "raw JSON" in migration

    assert "CREATE TABLE IF NOT EXISTS macro_event_probabilities" in core_sql
    assert "UNIQUE(source, market_slug, outcome)" in core_sql
    assert "macro_event_probabilities" in schema.CORE_TABLES


def test_b3_route_is_read_only_sync_and_returns_disclaimer(monkeypatch):
    methods_by_path = {
        route.path: route.methods
        for route in router.routes
        if getattr(route, "path", "").startswith("/macro/event-probabilities")
    }

    assert methods_by_path["/macro/event-probabilities"] == {"GET"}
    endpoints = [route.endpoint for route in router.routes if getattr(route, "path", "") == "/macro/event-probabilities"]
    assert endpoints and not inspect.iscoroutinefunction(endpoints[0])

    monkeypatch.setattr(service, "fetch_all", lambda *args, **kwargs: [])
    assert service.list_event_probabilities(category="macro") == {"disclaimer": "非投资依据", "rows": []}


def test_b3_polymarket_parser_normalizes_outcomes_and_clamps_probabilities():
    rows = service.normalize_polymarket_market(
        {
            "slug": "fed-cut-2026",
            "question": "Will the Fed cut rates in 2026?",
            "outcomes": '["Yes","No"]',
            "outcomePrices": '["1.2","-0.1"]',
            "volume": "1234.5",
            "endDate": "2026-12-31T00:00:00Z",
        }
    )

    assert [row["outcome"] for row in rows] == ["Yes", "No"]
    assert rows[0]["category"] == "rates"
    assert rows[0]["probability"] == Decimal("1.00000")
    assert rows[1]["probability"] == Decimal("0")
    assert rows[0]["end_date"].isoformat() == "2026-12-31"


def test_b3_fetch_uses_http_client_with_explicit_timeout(monkeypatch):
    calls: list[dict] = []

    class FakeResponse:
        def json(self):
            return [{"slug": "m", "question": "Q?", "outcomes": '["Yes"]', "outcomePrices": '["0.42"]'}]

    class FakeClient:
        def request(self, method, url, **kwargs):
            calls.append({"method": method, "url": url, **kwargs})
            return FakeResponse()

    monkeypatch.setattr(service, "get_shared_http_client", lambda: FakeClient())

    rows = service.fetch_polymarket_markets(limit=7)

    assert len(rows) == 1
    assert calls[0]["method"] == "GET"
    assert calls[0]["url"] == service.POLYMARKET_GAMMA_MARKETS_URL
    assert calls[0]["timeout"] == service.POLYMARKET_TIMEOUT_SECONDS
    assert calls[0]["params"]["limit"] == 7


def test_b3_upsert_uses_unique_key_and_never_references_trading_logic(monkeypatch):
    captured: list[tuple[str, dict]] = []
    monkeypatch.setattr(service, "execute", lambda sql, params=None: captured.append((sql, params or {})) or 1)

    service.upsert_event_probability(
        {
            "source": "polymarket",
            "market_slug": "macro-x",
            "question": "Macro question?",
            "category": "macro",
            "outcome": "YES",
            "probability": Decimal("0.55000"),
            "volume": Decimal("10"),
            "end_date": None,
            "resolved": False,
            "raw": {"ok": True},
        }
    )

    sql, params = captured[0]
    assert "ON CONFLICT (source, market_slug, outcome)" in sql
    assert "trade" not in Path("src/services/event/macro_event_probability_service.py").read_text().lower()
    assert params["probability"] == Decimal("0.55000")


def test_b3_task_and_periodic_scheduler_are_registered():
    source = Path("src/schedulers/jobs.py").read_text()

    assert "macro.polymarket_sync" in known_task_types()
    assert "def job_macro_polymarket_sync" in source
    assert 'name="macro_polymarket_sync"' in source
    assert "非投资依据" in source
