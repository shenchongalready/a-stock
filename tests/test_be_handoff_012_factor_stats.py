from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import analytics_routes
from src.services import event_query_service


def test_factor_stats_query_uses_outer_visible_event_time(monkeypatch):
    captured: dict[str, object] = {}

    def fake_fetch_all(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return []

    monkeypatch.setattr(event_query_service, "fetch_all", fake_fetch_all)

    rows = event_query_service.list_event_impacts_for_factor_stats(days=365)

    assert rows == []
    assert captured["params"] == {"days": 365, "limit": 5000}
    sql = str(captured["sql"])
    assert sql.count("ORDER BY COALESCE(e.event_time, i.created_at) DESC") == 1
    assert "ORDER BY COALESCE(i.event_time, i.created_at) DESC" in sql


def test_factor_stats_endpoint_days_365_returns_success(monkeypatch):
    monkeypatch.setattr(event_query_service, "fetch_all", lambda *_args, **_kwargs: [])
    app = FastAPI()
    app.include_router(analytics_routes.router)
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/analytics/events/factor-stats?days=365")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["data"]["days"] == 365
    assert body["data"]["samples"] == 0
    assert isinstance(body["data"]["event_type_stats"], list)
