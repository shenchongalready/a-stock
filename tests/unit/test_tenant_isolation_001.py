from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from src.services.ops import recommendation_service


pytestmark = pytest.mark.unit


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, captured: dict[str, Any], rows: list[dict[str, Any]]) -> None:
        self.captured = captured
        self.rows = rows

    def execute(self, sql, params=None):
        self.captured["sql"] = str(sql)
        self.captured["params"] = dict(params or {})
        return _FakeResult(self.rows)


def test_ti2_recommendation_listing_requires_user_id_before_query(monkeypatch):
    called = False

    @contextmanager
    def fake_session_scope():
        nonlocal called
        called = True
        yield _FakeSession({}, [])

    monkeypatch.setattr(recommendation_service, "session_scope", fake_session_scope)

    with pytest.raises(ValueError, match="user_id is required"):
        recommendation_service.list_recommendations(user_id=None)  # type: ignore[arg-type]

    assert called is False


def test_ti2_recommendation_listing_always_scopes_by_user_id(monkeypatch):
    captured: dict[str, Any] = {}

    @contextmanager
    def fake_session_scope():
        yield _FakeSession(captured, [{"id": 1, "user_id": 7, "status": "OPEN"}])

    monkeypatch.setattr(recommendation_service, "session_scope", fake_session_scope)

    rows = recommendation_service.list_recommendations(user_id=7, status="OPEN")

    assert rows == [{"id": 1, "user_id": 7, "status": "OPEN"}]
    assert "user_id = :user_id" in captured["sql"]
    assert captured["params"]["user_id"] == 7
    assert captured["params"]["status"] == "OPEN"


def test_ti2_recommendation_stats_requires_and_scopes_user_id(monkeypatch):
    captured: dict[str, Any] = {}

    with pytest.raises(ValueError, match="user_id is required"):
        recommendation_service.recommendation_stats(user_id=None)  # type: ignore[arg-type]

    @contextmanager
    def fake_session_scope():
        yield _FakeSession(
            captured,
            [
                {"id": 1, "user_id": 7, "status": "SUCCESS", "actual_return": "0.10"},
                {"id": 2, "user_id": 7, "status": "FAILED", "actual_return": "-0.05"},
            ],
        )

    monkeypatch.setattr(recommendation_service, "session_scope", fake_session_scope)

    stats = recommendation_service.recommendation_stats(user_id=7)

    assert "user_id = :user_id" in captured["sql"]
    assert captured["params"]["user_id"] == 7
    assert stats["total_evaluated"] == 2
    assert stats["win_rate"] == 0.5


def test_ti2_legacy_unscoped_report_helpers_are_removed():
    report_source = Path("src/services/report/report_service.py").read_text(encoding="utf-8")
    notification_source = Path("src/services/ops/notification_service.py").read_text(encoding="utf-8")

    assert "def list_reports(" not in report_source
    assert "def get_report(" not in report_source
    assert "def mark_report_status(" not in report_source
    assert "def send_report(" not in notification_source
    assert "def send_report_document(" in notification_source
