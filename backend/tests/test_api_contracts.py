from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute

from src.api.router import router
from src.infrastructure.exceptions import AppError, register_exception_handlers
from src.infrastructure.llm_client import LLMClientError
from pathlib import Path


def _methods_by_path() -> dict[str, set[str]]:
    routes: dict[str, set[str]] = {}
    for route in router.routes:
        if isinstance(route, APIRoute):
            routes.setdefault(route.path, set()).update(route.methods or set())
    return routes


def test_stock_analysis_routes_use_stock_scoped_contract_only() -> None:
    routes = _methods_by_path()

    assert "POST" in routes["/stocks/{ts_code}/analyze"]
    assert "POST" in routes["/stocks/{ts_code}/analyze/async"]
    assert "/workflows/stock-analysis" not in routes
    assert "/workflows/stock-analysis/async" not in routes


def test_legacy_account_and_investment_routes_are_not_registered() -> None:
    routes = _methods_by_path()
    router_source = Path("src/api/router.py").read_text(encoding="utf-8")

    for path in (
        "/families",
        "/families/{family_id}",
        "/users",
        "/users/me",
        "/broker-accounts",
        "/portfolios",
        "/positions",
        "/positions/{path:path}",
        "/trades",
        "/trades/{path:path}",
        "/trade-reviews",
        "/trade-reviews/{path:path}",
        "/broker-api-sync",
        "/workflows/trade-review",
    ):
        assert path not in routes

    assert not Path("src/api/routes.py").exists()
    assert "src.api.routes" not in router_source
    assert "legacy_router" not in router_source

    assert "GET" in routes["/auth/me"]
    assert "GET" in routes["/investment-accounts"]
    assert "GET" in routes["/investment-accounts/positions"]
    assert "GET" in routes["/investment-accounts/trades"]
    assert "GET" in routes["/research-portfolios"]
    assert "POST" in routes["/research-portfolios"]
    assert "POST" in routes["/research-portfolios/from-account-snapshot"]
    assert "POST" in routes["/research-portfolios/from-position-suggestions"]
    assert "GET" in routes["/research-portfolios/shared-with-me"]
    assert "POST" in routes["/research-portfolios/shares/{share_id}/copy"]
    assert "DELETE" in routes["/research-portfolios/shares/{share_id}"]
    assert "GET" in routes["/research-portfolios/{portfolio_id}"]
    assert "PUT" in routes["/research-portfolios/{portfolio_id}"]
    assert "DELETE" in routes["/research-portfolios/{portfolio_id}"]
    assert "POST" in routes["/research-portfolios/{portfolio_id}/copy"]
    assert "GET" in routes["/research-portfolios/{portfolio_id}/shares"]
    assert "POST" in routes["/research-portfolios/{portfolio_id}/shares"]
    assert "POST" in routes["/research-portfolios/{portfolio_id}/archive"]
    assert "PUT" in routes["/research-portfolios/{portfolio_id}/positions"]
    # DM-3 Phase 2: PUT .../positions/bulk pruned (Part A 删候选, zero callers).
    assert "DELETE" in routes["/research-portfolios/{portfolio_id}/positions/{ts_code}"]
    assert "GET" in routes["/research-portfolios/{portfolio_id}/compare"]
    assert "POST" in routes["/research-portfolios/{portfolio_id}/backtest"]
    assert "GET" in routes["/research-portfolios/{portfolio_id}/rebalance-draft"]
    assert "GET" in routes["/research-portfolios/{portfolio_id}/risk-budget"]


def test_core_report_input_routes_exist() -> None:
    routes = _methods_by_path()

    assert "GET" in routes["/analytics/stocks/{ts_code}/data-quality"]
    # DM-3 Phase 2: GET .../report-inputs pruned (Part A 删候选; report-input-snapshot is the live one).
    assert "GET" in routes["/analytics/stocks/{ts_code}/report-input-snapshot"]
    assert "GET" in routes["/analytics/stocks/{ts_code}/report-readiness"]
    assert "GET" in routes["/analytics/stocks/{ts_code}/factor-history-summary"]
    assert "GET" in routes["/analytics/portfolio/risk-snapshot"]


def test_database_health_routes_exist() -> None:
    routes = _methods_by_path()

    assert "GET" in routes["/health/db"]
    assert "GET" in routes["/health/postgres"]
    assert "GET" in routes["/admin/ops/dashboard"]
    assert "GET" in routes["/admin/data-sync/strategy"]
    assert "GET" in routes["/admin/data-sync/coverage-snapshot"]
    assert "POST" in routes["/admin/data-sync/coverage-snapshot/async"]
    assert "GET" in routes["/admin/events/study-snapshot"]
    assert "POST" in routes["/admin/events/study-snapshot/async"]
    assert "GET" in routes["/admin/providers/health-snapshot"]
    assert "POST" in routes["/admin/providers/health-snapshot/async"]
    assert "GET" in routes["/admin/data-sync/backfill-plan"]
    assert "GET" in routes["/admin/data-sync/catch-up-plan"]
    assert "POST" in routes["/admin/data-sync/catch-up/async"]
    assert "GET" in routes["/admin/timescale/reconciliation"]
    assert "GET" in routes["/admin/timescale/diff"]
    assert "GET" in routes["/admin/timescale/replay-plan"]
    assert "POST" in routes["/admin/timescale/replay"]
    assert "POST" in routes["/admin/timescale/parquet-export"]
    # DM-3 Phase 2: market-signals/coverage (GET) + backfill (sync POST) pruned (Part A 删候选);
    # quality + backfill/async stay live.
    assert "GET" in routes["/admin/timescale/market-signals/quality"]
    assert "POST" in routes["/admin/timescale/market-signals/backfill/async"]
    assert "GET" in routes["/admin/news/governance-audit"]
    assert "POST" in routes["/admin/news/ingest-batches/{batch_id}/replay"]
    assert "GET" in routes["/admin/object-assets"]
    assert "GET" in routes["/admin/object-assets/{asset_id}/content"]
    assert "GET" in routes["/admin/object-storage/status"]
    assert "GET" in routes["/admin/analytics-store/status"]
    assert "GET" in routes["/admin/object-access-audits"]
    assert "GET" in routes["/admin/news-object-refs"]
    assert "GET" in routes["/object-assets/{asset_id}/content"]
    assert "GET" in routes["/news/{news_id}/object-refs"]
    assert "/admin/database/init" not in routes


def test_task_routes_exist() -> None:
    routes = _methods_by_path()

    assert "GET" in routes["/tasks/types"]
    # DM-3 Phase 2: POST /tasks pruned (Part A 删候选); GET /tasks + per-task routes stay live.
    assert "GET" in routes["/tasks"]
    assert "GET" in routes["/tasks/{task_id}"]
    assert "POST" in routes["/tasks/{task_id}/cancel"]
    assert "POST" in routes["/reports/premarket/generate/async"]
    assert "POST" in routes["/stocks/{ts_code}/analyze/async"]
    assert "POST" in routes["/workflows/event-driven-report/async"]
    assert "POST" in routes["/news/sync/async"]
    assert "POST" in routes["/market/holdings/sync/async"]
    assert "POST" in routes["/market/incremental-sync/async"]
    assert "POST" in routes["/market/backfill/async"]
    assert "POST" in routes["/market/repair/async"]
    assert "POST" in routes["/fundamentals/incremental-sync/targets"]
    assert "POST" in routes["/fundamentals/incremental-sync/async"]
    assert "POST" in routes["/analytics/announcement-insights/backfill/async"]
    assert "POST" in routes["/research/insights/{info_code}/async"]
    assert "POST" in routes["/events/backfill-validation-history/async"]
    assert "POST" in routes["/events/sync-market-signals/async"]
    assert "POST" in routes["/events/backfill-market-signals/async"]


def test_global_exception_handlers_preserve_existing_detail_contract() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/http-string")
    def http_string():
        raise HTTPException(status_code=404, detail="missing", headers={"X-Test-Reason": "kept"})

    @app.get("/http-dict")
    def http_dict():
        raise HTTPException(status_code=400, detail={"field": "bad"})

    @app.get("/lookup")
    def lookup():
        raise LookupError("resource not found")

    @app.get("/llm")
    def llm():
        raise LLMClientError("llm unavailable")

    @app.get("/app-error")
    def app_error():
        raise AppError("domain failed", code="DOMAIN_FAILED", data={"id": 1})

    @app.get("/validation")
    def validation(limit: int):
        return {"limit": limit}

    client = TestClient(app, raise_server_exceptions=False)

    http_string_response = client.get("/http-string")
    assert http_string_response.status_code == 404
    assert http_string_response.json() == {"detail": "missing"}
    assert http_string_response.headers["x-test-reason"] == "kept"

    http_dict_response = client.get("/http-dict")
    assert http_dict_response.status_code == 400
    assert http_dict_response.json() == {"detail": {"field": "bad"}}

    lookup_response = client.get("/lookup")
    assert lookup_response.status_code == 404
    assert lookup_response.json() == {"detail": "resource not found"}

    llm_response = client.get("/llm")
    assert llm_response.status_code == 400
    assert llm_response.json() == {"detail": "llm unavailable"}

    app_error_response = client.get("/app-error")
    assert app_error_response.status_code == 400
    assert app_error_response.json() == {
        "success": False,
        "code": "DOMAIN_FAILED",
        "message": "domain failed",
        "data": {"id": 1},
    }

    validation_response = client.get("/validation", params={"limit": "abc"})
    assert validation_response.status_code == 422
    validation_body = validation_response.json()
    assert set(validation_body) == {"detail"}
    assert validation_body["detail"][0]["type"] == "int_parsing"
    assert validation_body["detail"][0]["loc"] == ["query", "limit"]
