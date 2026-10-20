"""K-32 contract truth gates for alert distance units and list OpenAPI."""

from __future__ import annotations

import copy
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.api.alert_rule_routes as alert_routes
import src.api.decision_journal_routes as decision_routes
import src.services.alert_rule.crud as alert_crud
import src.services.alert_rule.helpers as alert_helpers
from src.api.auth_dependencies import current_user
from scripts.export_api_route_manifest import iter_api_routes


pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("rule_type", "distance", "unit"),
    [
        ("PRICE_REACH_BUY", None, "relative_ratio"),
        ("PRICE_REACH_SELL", Decimal("0"), "relative_ratio"),
        ("STOP_LOSS", Decimal("-0.1250000000000000001"), "relative_ratio"),
        ("TAKE_PROFIT", Decimal("0.1234567890123456789"), "relative_ratio"),
        ("DROP_BELOW_COST_PCT", Decimal("-0.03125"), "ratio_delta"),
        ("VALUATION_LOW_PCTL", Decimal("0"), "percentile_delta"),
        ("MAJOR_NEGATIVE_EVENT", Decimal("2.75"), "score_delta"),
        ("FUTURE_UNKNOWN_RULE", Decimal("-9.5"), None),
    ],
)
def test_alert_distance_value_is_exact_copy_and_unit_is_rule_specific(
    rule_type: str,
    distance: Decimal | None,
    unit: str | None,
) -> None:
    raw = {
        "id": 11,
        "rule_type": rule_type,
        "status": "ACTIVE",
        "last_distance_pct": distance,
        "legacy_marker": {"unchanged": True},
    }
    before = copy.deepcopy(raw)

    public = alert_helpers._with_price_basis(raw)

    assert public is not None and public is not raw
    assert raw == before
    assert public["last_distance_pct"] == distance
    assert public["last_distance"] is distance
    assert public["last_distance_unit"] == unit
    baseline = {
        **raw,
        "price_basis": alert_helpers.PRICE_BASIS,
        "evaluation_status": alert_helpers._evaluation_status(rule_type),
    }
    assert {key: public[key] for key in baseline} == baseline
    assert set(public) - set(baseline) == {"last_distance", "last_distance_unit"}


def test_non_alert_price_basis_projection_does_not_gain_distance_fields() -> None:
    quote_or_action = {"id": 3, "last_distance_pct": Decimal("0.5")}
    public = alert_helpers._with_price_basis(quote_or_action)

    assert public is not None
    assert "last_distance" not in public
    assert "last_distance_unit" not in public
    assert public["last_distance_pct"] == Decimal("0.5")


def test_create_list_detail_update_delete_share_projection_without_mutating_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = {
        "id": 71,
        "user_id": 7,
        "ts_code": "000001.SZ",
        "stock_name": "平安银行",
        "rule_type": "STOP_LOSS",
        "comparator": "LTE",
        "threshold_value": Decimal("10"),
        "last_distance_pct": Decimal("-0.01234567890123456789"),
        "status": "ACTIVE",
        "legacy_marker": ["preserve", 0],
    }
    before = copy.deepcopy(raw)
    monkeypatch.setattr(alert_crud, "fetch_one_returning", lambda *_args, **_kwargs: raw)
    monkeypatch.setattr(alert_crud, "fetch_one", lambda *_args, **_kwargs: raw)
    monkeypatch.setattr(
        alert_crud,
        "fetch_page",
        lambda *_args, **_kwargs: {"rows": [raw], "total": 1, "limit": 50, "offset": 0},
    )

    created = alert_crud.create_alert_rule(
        7,
        {
            "ts_code": "000001.SZ",
            "stock_name": "平安银行",
            "rule_type": "STOP_LOSS",
            "threshold_value": Decimal("10"),
        },
    )
    listed_page = alert_crud.list_alert_rules(7)
    detailed = alert_crud.get_alert_rule(7, 71)
    updated = alert_crud.update_alert_rule(7, 71, {})
    deleted = alert_crud.delete_alert_rule(7, 71)

    expected_keys = set(raw) | {
        "price_basis",
        "evaluation_status",
        "last_distance",
        "last_distance_unit",
    }
    for public in (created, listed_page["rows"][0], detailed, updated, deleted):
        assert set(public) == expected_keys
        assert public["last_distance_pct"] == raw["last_distance_pct"]
        assert public["last_distance"] == raw["last_distance_pct"]
        assert public["last_distance_unit"] == "relative_ratio"
        assert public["legacy_marker"] == raw["legacy_marker"]
        assert public is not raw
    assert listed_page == {
        "rows": [listed_page["rows"][0]],
        "total": 1,
        "limit": 50,
        "offset": 0,
        "price_basis": alert_helpers.PRICE_BASIS,
    }
    assert raw == before


def test_openapi_list_models_match_runtime_envelopes_without_items() -> None:
    app = FastAPI()
    app.include_router(alert_routes.router)
    app.include_router(decision_routes.router)
    schema = app.openapi()
    schemas = schema["components"]["schemas"]

    trade_page = schemas["TradePlanListResponse"]
    alert_page = schemas["AlertRuleListResponse"]
    alert_rule = schemas["AlertRule"]
    assert set(trade_page["properties"]) == {"rows", "total", "limit", "offset"}
    assert set(alert_page["properties"]) == {"rows", "total", "limit", "offset", "price_basis"}
    assert "items" not in trade_page["properties"]
    assert "items" not in alert_page["properties"]
    assert {"last_distance_pct", "last_distance", "last_distance_unit"}.issubset(alert_rule["properties"])

    unit_schema = alert_rule["properties"]["last_distance_unit"]
    enum_values = next(branch["enum"] for branch in unit_schema["anyOf"] if "enum" in branch)
    assert set(enum_values) == {"relative_ratio", "ratio_delta", "percentile_delta", "score_delta"}

    for path in ("/trade-plans", "/alert-rules"):
        route = next(
            route
            for route in iter_api_routes(app)
            if getattr(route, "path", None) == path
        )
        assert route.response_model is None


def test_trade_plan_page_runtime_bytes_are_unchanged_by_openapi_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    page = {
        "rows": [
            {
                "id": 9,
                "status": "ACTIVE",
                "source_report_id": 4,
                "runtime_passthrough": {"zero": 0},
            }
        ],
        "total": 1,
        "limit": 50,
        "offset": 0,
    }
    captured: dict[str, Any] = {}

    def fake_list(user_id: int, **kwargs: Any) -> dict[str, Any]:
        captured.update({"user_id": user_id, **kwargs})
        return copy.deepcopy(page)

    monkeypatch.setattr(decision_routes.service, "list_trade_plans", fake_list)
    app = FastAPI()
    app.include_router(decision_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)

    with TestClient(app) as client:
        response = client.get("/trade-plans")

    assert response.status_code == 200
    assert response.content == (
        b'{"success":true,"message":"ok","data":{"rows":[{"id":9,"status":"ACTIVE",'
        b'"source_report_id":4,"runtime_passthrough":{"zero":0}}],"total":1,"limit":50,"offset":0}}'
    )
    assert captured == {
        "user_id": 7,
        "status": None,
        "ts_code": None,
        "portfolio_id": None,
        "limit": 50,
        "offset": 0,
    }


def test_empty_trade_plan_page_runtime_bytes_are_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        decision_routes.service,
        "list_trade_plans",
        lambda *_args, **_kwargs: {"rows": [], "total": 0, "limit": 50, "offset": 0},
    )
    app = FastAPI()
    app.include_router(decision_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)

    with TestClient(app) as client:
        response = client.get("/trade-plans")

    assert response.status_code == 200
    assert response.content == (
        b'{"success":true,"message":"ok","data":{"rows":[],"total":0,"limit":50,"offset":0}}'
    )


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (
            [],
            b'{"success":true,"message":"ok","data":{"rows":[],"total":0,"limit":50,"offset":0,'
            b'"price_basis":"INTRADAY_1M"}}',
        ),
        (
            [
                {
                    "id": 5,
                    "status": "ACTIVE",
                    "rule_type": "MAJOR_NEGATIVE_EVENT",
                    "last_distance_pct": -0.25,
                    "last_distance": -0.25,
                    "last_distance_unit": "score_delta",
                    "runtime_passthrough": {"zero": 0},
                }
            ],
            b'{"success":true,"message":"ok","data":{"rows":[{"id":5,"status":"ACTIVE",'
            b'"rule_type":"MAJOR_NEGATIVE_EVENT","last_distance_pct":-0.25,"last_distance":-0.25,'
            b'"last_distance_unit":"score_delta","runtime_passthrough":{"zero":0}}],"total":1,'
            b'"limit":50,"offset":0,"price_basis":"INTRADAY_1M"}}',
        ),
    ],
)
def test_alert_rule_empty_and_nonempty_pages_keep_runtime_bytes_except_additive_distance(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[dict[str, Any]],
    expected: bytes,
) -> None:
    page = {
        "rows": rows,
        "total": len(rows),
        "limit": 50,
        "offset": 0,
        "price_basis": alert_helpers.PRICE_BASIS,
    }
    monkeypatch.setattr(alert_routes.service, "list_alert_rules", lambda *_args, **_kwargs: copy.deepcopy(page))
    app = FastAPI()
    app.include_router(alert_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)

    with TestClient(app) as client:
        response = client.get("/alert-rules")

    assert response.status_code == 200
    assert response.content == expected
