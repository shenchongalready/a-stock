from __future__ import annotations

import pytest

from src.infrastructure.postgres import postgres_health
from src.services.news.news_governance_audit_service import build_news_governance_audit


def test_db002_news_closure_audit_gates_are_ready() -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    audit = build_news_governance_audit(include_timescale=False)

    assert audit["duckdb_retirement"]["physical_file_exists"] is False
    assert audit["duckdb_retirement"]["forbidden_runtime_hits"] == []
    for gate in ("DB-002D", "DB-002E", "DB-002F", "NEWS-002C", "NEWS-002D", "NEWS-002F"):
        assert audit["gates"][gate]["status"] == "ready"

    assert audit["public_research"]["status"] == "ready"
    assert audit["news_replay_and_search"]["search"]["status"] == "ready"
    assert audit["news_replay_and_search"]["replay"]["provider_replay"]["plan_supported"] is True
    assert audit["news_replay_and_search"]["replay"]["provider_replay"]["execution_supported"] is True
    assert audit["news_replay_and_search"]["replay"]["provider_replay"]["endpoint"].endswith("/replay")
