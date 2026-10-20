from __future__ import annotations

from datetime import date

import pytest

from src.services.event import event_narrative_service
from src.services.factor import factor_science_prep_service
from src.services.factor.factor_science_prep_parts import financial as fs_financial  # B3 拆分:_event_scores 落 financial part,fetch_all mock 靶随之
from src.services.alert_rule import helpers as alert_helpers


pytestmark = pytest.mark.unit


def test_factor_science_event_scores_reads_canonical_event_stock_impacts(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_all(sql: str, params: dict[str, object]) -> list[dict[str, object]]:
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(fs_financial, "fetch_all", fake_fetch_all)

    assert factor_science_prep_service._event_scores(date(2026, 6, 16), ["000001.SZ"]) == {}
    sql = str(captured["sql"])
    assert "FROM event_stock_impacts" in sql
    assert "event_a_share_impacts" not in sql


def test_event_narrative_impact_table_is_canonical_even_if_legacy_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(event_narrative_service, "_table_exists", lambda table: table == "event_a_share_impacts")

    assert event_narrative_service._impact_table_name() == "event_stock_impacts"


def test_alert_rule_impact_table_does_not_fallback_to_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(alert_helpers, "_table_exists", lambda table: table == "event_a_share_impacts")

    assert alert_helpers._impact_table_name() is None
