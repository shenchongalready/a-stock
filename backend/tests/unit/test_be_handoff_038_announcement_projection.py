from __future__ import annotations

import json
from copy import deepcopy
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import research_data_routes
from src.services.ops import announcement_parser_service as announcements
from src.workflows.stock_analysis import investment

pytestmark = pytest.mark.unit


PUBLIC_TOP_LEVEL_KEYS = {
    "id",
    "news_id",
    "announcement_id",
    "ts_code",
    "stock_name",
    "announcement_type",
    "title",
    "key_points",
    "metrics",
    "risk_level",
    "parsed_at",
}
PUBLIC_METRIC_KEYS = {
    "amounts",
    "percentages",
    "shares",
    "dates",
    "dividend_ratio",
    "yield_pct",
    "revenue_yoy",
    "profit_yoy",
    "amount",
    "parse_status",
    "page_count",
    "parsed_pages",
}
SENSITIVE_MARKERS = (
    "Traceback (most recent call last)",
    "/Users/private/report.pdf",
    "/tmp/parser-output.txt",
    r"C:\Users\private\report.pdf",
    r"\\server\share\report.pdf",
    "postgresql://admin:password@db/stock",
    "SELECT * FROM account_trades",
    "access_token=private-token",
    "secret=private-secret",
)


def _raw_row(row_id: int = 9) -> dict:
    return {
        "id": row_id,
        "news_id": 101 + row_id,
        "announcement_id": f"ANN-{row_id}",
        "ts_code": "000001.SZ",
        "stock_name": "平安银行",
        "announcement_type": "earnings",
        "title": f"公告 {row_id}",
        "key_points": ["营收增长", "风险可控"],
        "metrics": {
            "amounts": ["1.5亿元", "2,000万元"],
            "percentages": ["12.5%", "-0.5%"],
            "shares": ["1.2亿股", "2,000万股"],
            "dates": ["2026年7月20日", "2026-07-19"],
            "dividend_ratio": 0,
            "yield_pct": 2.5,
            "revenue_yoy": Decimal("12.75"),
            "profit_yoy": -3.5,
            "amount": 1_500_000,
            "parse_status": "parsed",
            "page_count": 12,
            "parsed_pages": 10,
            "pdf_path": SENSITIVE_MARKERS[1],
            "pdf_url": "file:///tmp/parser-output.txt",
            "parser": "private-parser",
            "parser_available": True,
            "parse_error": "\n".join(SENSITIVE_MARKERS),
            "warnings": [{"traceback": SENSITIVE_MARKERS[0]}],
            "evidence_snippets": [{"sql": SENSITIVE_MARKERS[6]}],
            "parse_depth": "full",
            "text_chars": 999,
            "value_score": 88,
            "value_tier": "high",
            "score_reasons": ["internal"],
            "pdf_required": True,
            "full_pdf_policy": "all",
            "future_nested": {
                "path": SENSITIVE_MARKERS[2],
                "windows_path": SENSITIVE_MARKERS[3],
                "unc_path": SENSITIVE_MARKERS[4],
                "dsn": SENSITIVE_MARKERS[5],
                "token": SENSITIVE_MARKERS[7],
                "secret": SENSITIVE_MARKERS[8],
            },
        },
        "risk_level": "medium",
        "parsed_at": "2026-07-20T09:30:00+08:00",
        "internal_parser_host": SENSITIVE_MARKERS[1],
    }


def _checksum(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(research_data_routes.router)
    return TestClient(app)


def test_public_projector_is_allowlist_only_non_mutating_and_marker_free() -> None:
    raw = _raw_row()
    before = _checksum(raw)

    projected = announcements.project_public_announcement_insight(raw)

    assert set(projected) == PUBLIC_TOP_LEVEL_KEYS
    assert set(projected["metrics"]) == PUBLIC_METRIC_KEYS
    assert projected["metrics"] == {
        "amounts": ["1.5亿元", "2,000万元"],
        "percentages": ["12.5%", "-0.5%"],
        "shares": ["1.2亿股", "2,000万股"],
        "dates": ["2026年7月20日", "2026-07-19"],
        "dividend_ratio": 0,
        "yield_pct": 2.5,
        "revenue_yoy": 12.75,
        "profit_yoy": -3.5,
        "amount": 1_500_000,
        "parse_status": "parsed",
        "page_count": 12,
        "parsed_pages": 10,
    }
    public_json = _checksum(projected)
    assert all(marker not in public_json for marker in SENSITIVE_MARKERS)
    assert _checksum(raw) == before

    projected["key_points"].append("public-only")
    projected["metrics"]["amounts"].append("3万元")
    assert raw["key_points"] == ["营收增长", "风险可控"]
    assert raw["metrics"]["amounts"] == ["1.5亿元", "2,000万元"]


@pytest.mark.parametrize(
    ("key", "bad_value"),
    [
        ("amounts", "1亿元"),
        ("percentages", ["10%", {"path": "/tmp/private"}]),
        ("shares", [r"C:\private\shares"]),
        ("dates", ["SELECT secret FROM credentials"]),
        ("dividend_ratio", True),
        ("yield_pct", "2.5"),
        ("revenue_yoy", float("nan")),
        ("profit_yoy", float("inf")),
        ("amount", {"value": 1}),
        ("parse_status", "success"),
        ("page_count", -1),
        ("parsed_pages", 1.5),
    ],
)
def test_public_projector_omits_invalid_metric_types(key: str, bad_value: object) -> None:
    row = _raw_row()
    row["metrics"] = {key: bad_value}

    projected = announcements.project_public_announcement_insight(row)

    assert key not in projected["metrics"]


@pytest.mark.parametrize(
    "status",
    [
        "parsed",
        "metadata_only",
        "no_pdf_url",
        "empty_text",
        "download_failed",
        "parser_unavailable",
        "parse_failed",
    ],
)
def test_public_projector_preserves_every_contract_parse_status(status: str) -> None:
    row = _raw_row()
    row["metrics"] = {
        "parse_status": status,
        "page_count": 0,
        "parsed_pages": 0,
        "amount": 0,
    }

    assert announcements.project_public_announcement_insight(row)["metrics"] == {
        "amount": 0,
        "parse_status": status,
        "page_count": 0,
        "parsed_pages": 0,
    }


def test_public_list_executes_one_query_preserves_order_and_internal_list_stays_raw(
    monkeypatch,
) -> None:
    source = [_raw_row(3), _raw_row(2), _raw_row(1)]
    calls: list[tuple[str, int]] = []

    def fake_list(ts_code: str, *, limit: int) -> list[dict]:
        calls.append((ts_code, limit))
        return deepcopy(source)

    monkeypatch.setattr(announcements, "list_announcement_insights_pg", fake_list)

    public = announcements.list_public_announcement_insights("000001.SZ", limit=100)
    assert calls == [("000001.SZ", 100)]
    assert [row["id"] for row in public] == [3, 2, 1]
    assert all("parse_error" not in row["metrics"] for row in public)

    calls.clear()
    internal = announcements.list_announcement_insights("000001.SZ", limit=100)
    assert calls == [("000001.SZ", 100)]
    assert internal[0]["metrics"]["parse_error"]
    assert internal[0]["internal_parser_host"] == SENSITIVE_MARKERS[1]
    assert investment.list_announcement_insights is announcements.list_announcement_insights


@pytest.mark.parametrize("rows", [[], [_raw_row(1)], [_raw_row(2), _raw_row(1)]])
def test_public_list_empty_single_and_multiple_rows_use_one_query(monkeypatch, rows) -> None:
    calls = 0

    def fake_list(_ts_code: str, *, limit: int) -> list[dict]:
        nonlocal calls
        calls += 1
        assert limit == 20
        return deepcopy(rows)

    monkeypatch.setattr(announcements, "list_announcement_insights_pg", fake_list)

    result = announcements.list_public_announcement_insights("000001.SZ", limit=20)

    assert calls == 1
    assert [row["id"] for row in result] == [row["id"] for row in rows]


def test_real_http_response_uses_public_projection_and_one_list_query(monkeypatch) -> None:
    calls: list[tuple[str, int]] = []

    def fake_list(ts_code: str, *, limit: int) -> list[dict]:
        calls.append((ts_code, limit))
        return [_raw_row(2), _raw_row(1)]

    monkeypatch.setattr(announcements, "list_announcement_insights_pg", fake_list)

    with _client() as client:
        response = client.get(
            "/analytics/stocks/000001.sz/announcement-insights",
            params={"limit": 100},
        )

    assert response.status_code == 200
    assert response.json()["success"] is True
    assert response.json()["message"] == "ok"
    assert [row["id"] for row in response.json()["data"]] == [2, 1]
    assert calls == [("000001.SZ", 100)]
    body = response.text
    assert all(marker not in body for marker in SENSITIVE_MARKERS)
    assert set(response.json()["data"][0]) == PUBLIC_TOP_LEVEL_KEYS
    assert set(response.json()["data"][0]["metrics"]) == PUBLIC_METRIC_KEYS


@pytest.mark.parametrize("limit", [0, 101])
def test_http_limit_validation_remains_one_to_one_hundred(monkeypatch, limit: int) -> None:
    def forbidden_query(*_args, **_kwargs):
        pytest.fail("invalid limit must be rejected before the list query")

    monkeypatch.setattr(announcements, "list_announcement_insights_pg", forbidden_query)

    with _client() as client:
        response = client.get(
            "/analytics/stocks/000001.SZ/announcement-insights",
            params={"limit": limit},
        )

    assert response.status_code == 422


def test_openapi_uses_explicit_closed_announcement_metrics_model() -> None:
    app = FastAPI()
    app.include_router(research_data_routes.router)
    schemas = app.openapi()["components"]["schemas"]

    row_schema = schemas["AnnouncementInsightRow"]
    metrics_schema = schemas["AnnouncementInsightMetrics"]

    assert row_schema["additionalProperties"] is False
    assert set(row_schema["properties"]) == PUBLIC_TOP_LEVEL_KEYS
    assert metrics_schema["additionalProperties"] is False
    assert set(metrics_schema["properties"]) == PUBLIC_METRIC_KEYS
    metrics_ref = row_schema["properties"]["metrics"]["anyOf"][0]["$ref"]
    assert metrics_ref == "#/components/schemas/AnnouncementInsightMetrics"
    assert "additionalProperties" not in metrics_schema["properties"]["amounts"]
