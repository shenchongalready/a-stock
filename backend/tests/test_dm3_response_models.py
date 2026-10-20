"""DM-3 · response_model JSON-neutrality gate (Bucket A, real response_model).

For every Bucket A endpoint, adding ``response_model`` must not change the
runtime JSON. FastAPI without response_model emits ``jsonable_encoder(raw)``;
with response_model it emits ``jsonable_encoder(Model.model_validate(raw))``.
This gate asserts the two are byte-identical on representative rows carrying the
handlers' native types (tz-aware ``datetime``, ``Decimal``, nested rows) — the
serialization difference is type-driven, so typed fixtures exercise it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi.encoders import jsonable_encoder

from src.api.response_models import (
    ApiEnvelope,
    RecommendationEvaluateResult,
    RecommendationRow,
    RecommendationStats,
    SendReportResult,
)
from src.infrastructure.responses import success_response
from scripts.export_api_route_manifest import iter_api_routes

pytestmark = pytest.mark.unit


_REC_ROW = {
    "id": 1, "family_id": 3, "user_id": 7, "account_id": 2, "portfolio_id": None, "report_id": None,
    "ts_code": "600519.SH", "action": "BUY", "rationale": "理由",
    "recommended_at": datetime(2026, 6, 18, 9, 30, tzinfo=timezone.utc), "horizon_days": 5,
    "reference_price": Decimal("1680.5000"), "target_price": Decimal("2000.0000"),
    "stop_loss_price": Decimal("1500.0000"), "status": "OPEN", "actual_return": None,
    "evaluated_at": None, "notes": None,
}
_STATS = {
    "total_evaluated": 3,
    "success": 2,
    "failed": 1,
    "evaluated": 0,
    "win_rate": 2 / 3,
    "avg_return": Decimal("0.0123"),
    "direction_adjusted_return": Decimal("0.0345"),
}
_EVAL = {
    "evaluated_count": 1,
    "details": [{
        "id": 1, "skipped": False, "actual_return": Decimal("0.05"), "due_return": Decimal("0.05"),
        "floating_return": None, "return_kind": "due_return", "due_date": "2026-06-23",
        "due_trade_date": "2026-06-23", "latest_trade_date": "2026-06-23", "status": "SUCCESS", "row": _REC_ROW,
    }],
}
_SEND = {"report_id": 9, "any_ok": True, "results": [
    {"channel": "email", "ok": True, "target": "a@b", "error": None, "log_id": 3, "attempt_count": 1}]}

CASES = [
    ("GET /recommendations", list[RecommendationRow], [_REC_ROW]),
    ("GET /recommendations/stats", RecommendationStats, _STATS),
    ("POST /recommendations/evaluate", RecommendationEvaluateResult, _EVAL),
    ("POST /notifications/send-report", SendReportResult, _SEND),
]


@pytest.mark.parametrize("name, model, raw", CASES, ids=[c[0] for c in CASES])
def test_response_model_is_json_neutral(name, model, raw) -> None:
    payload = success_response(data=raw)
    no_model = jsonable_encoder(payload)
    with_model = jsonable_encoder(ApiEnvelope[model].model_validate(payload))
    assert with_model == no_model


def test_catch_default_fields_required_present() -> None:
    # .catch(default) fields must be emitted (non-Optional in the model); a payload
    # missing them must fail validation rather than be silently defaulted/dropped.
    with pytest.raises(Exception):
        RecommendationStats.model_validate({"success": 1})  # missing total_evaluated/failed/evaluated
    with pytest.raises(Exception):
        SendReportResult.model_validate({"results": []})  # missing report_id/any_ok


def test_app_builds_with_response_models() -> None:
    # Importing the app builds the OpenAPI schema; invalid response_model decls raise here.
    from src.main import app

    paths = app.openapi()["paths"]
    assert "/recommendations" in paths and "/notifications/send-report" in paths


# --- Bucket B: responses= is OpenAPI-only (runtime JSON must be untouched) ---

_BUCKET_B = {
    "/reports", "/reports/premarket/latest", "/reports/{report_id}",
    "/analytics/portfolio/valuation", "/analytics/research/factor-conclusions",
    "/analytics/research/event-conclusions", "/analytics/report-readiness/scan",
    "/analytics/report-readiness/repair", "/quant/factors",
    "/quant/backtest/runs/{run_id}", "/stocks/{ts_code}/financial-indicators",
}


def test_bucket_b_routes_have_no_response_model() -> None:
    # responses={200:{"model":...}} documents the 200 in OpenAPI WITHOUT making
    # FastAPI re-serialize the handler return — so runtime JSON stays byte-identical.
    # Guard: none of these routes may carry a runtime response_model.
    from src.main import app

    seen: set[str] = set()
    for route in iter_api_routes(app):
        path = getattr(route, "path", None)
        if path in _BUCKET_B:
            seen.add(path)
            assert getattr(route, "response_model", None) is None, path
    assert seen == _BUCKET_B  # every Bucket B endpoint present


def test_bucket_b_documented_in_openapi() -> None:
    from src.main import app

    paths = app.openapi()["paths"]
    for p in _BUCKET_B:
        assert p in paths


# --- DM-3 Phase 3 · Bucket B sweep (~110 Part A endpoints) -------------------
# Same guard as Phase 1 Bucket B, grown per route-file batch. Architect ruling
# (2026-06-23): the Part A endpoints are consumed via ``as T`` casts (no zod
# safeParse net), so we default to Bucket B (responses=, runtime untouched).

_PHASE3_BUCKET_B = {
    # batch · auth_routes (/auth, /admin) — web/src/api/types/admin.ts
    "/auth/status", "/auth/bootstrap-admin", "/auth/register", "/auth/login",
    "/auth/logout", "/auth/me", "/auth/sessions", "/auth/sessions/{session_id}",
    "/auth/tokens", "/auth/tokens/{token_id}", "/auth/password-reset/consume",
    "/admin/users", "/admin/users/{user_id}/status", "/admin/invites",
    "/admin/invites/{invite_id}", "/admin/password-resets", "/admin/audit-logs",
    # batch · analytics_routes (/analytics) — analytics.ts/events.ts/factor.ts/research.ts/portfolio.ts
    "/analytics/market/regime", "/analytics/events/factor-stats",
    "/analytics/stocks/{ts_code}/data-quality",
    "/analytics/stocks/{ts_code}/valuation-percentile",
    "/analytics/stocks/{ts_code}/industry-comparison",
    "/analytics/stocks/{ts_code}/risk-score", "/analytics/stocks/{ts_code}/factors",
    "/analytics/stocks/{ts_code}/valuation-verdict",
    "/analytics/portfolio/overview", "/analytics/portfolio/risk-exposure",
    "/analytics/portfolio/risk-snapshot", "/analytics/portfolio/position-suggestions",
    # batch · research_data_routes (/research, /capital, /analytics stock-research)
    "/research/list", "/research/download/{info_code}",
    "/research/insights/{info_code}/async", "/research/stocks/{ts_code}/signals",
    "/capital/stocks/{ts_code}/snapshot", "/analytics/stocks/{ts_code}/eps-forecast",
    "/analytics/stocks/{ts_code}/concept-attribution",
    "/analytics/stocks/{ts_code}/announcement-insights",
    "/analytics/announcement-insights/backfill/async",
    # batch · stock_routes / technical_backtest_routes / management_routes(fundamentals)
    "/stocks/search", "/stocks/{ts_code}/daily-quotes", "/stocks/{ts_code}/adj-factors",
    "/stocks/{ts_code}/analyze", "/stocks/{ts_code}/analyze/async",
    "/technical/{ts_code}/indicators", "/technical/{ts_code}/signals",
    "/fundamentals/{ts_code}/income", "/fundamentals/{ts_code}/balance",
    "/fundamentals/{ts_code}/cashflow",
    # batch · market_routes / quote_routes (/market, /quote, /hot)
    "/quote/realtime", "/quote/intraday/{ts_code}", "/quote/fund-flow/{ts_code}",
    "/hot/stocks", "/hot/strong", "/hot/concepts",
    "/market/backfill", "/market/incremental-sync", "/market/sync-jobs",
    "/market/reconcile-stale", "/market/dragon-tiger", "/market/industry-fund-flow",
    # batch · news_event_routes / macro_event_routes (/news, /events, /macro)
    "/news", "/news/search", "/news/holdings", "/news/sync",
    "/news/postprocess/backfill/async", "/events/backfill-validation-history",
    "/events/backfill-market-signals", "/events/impacts", "/events/chains",
    "/events/by-stock/{ts_code}", "/macro/event-probabilities",
    # batch · account_workspace_routes (/investment-accounts)
    "/investment-accounts", "/investment-accounts/overview",
    "/investment-accounts/positions", "/investment-accounts/trades",
    "/investment-accounts/{account_id}/trades", "/investment-accounts/reviews",
    "/investment-accounts/risk", "/investment-accounts/position-suggestions",
    "/investment-accounts/news", "/investment-accounts/recalculate",
    # batch · research_portfolio_routes (/research-portfolios)
    "/research-portfolios", "/research-portfolios/{portfolio_id}",
    "/research-portfolios/{portfolio_id}/archive", "/research-portfolios/from-account-snapshot",
    "/research-portfolios/from-position-suggestions", "/research-portfolios/shared-with-me",
    "/research-portfolios/shares/{share_id}/copy", "/research-portfolios/shares/{share_id}",
    "/research-portfolios/{portfolio_id}/copy", "/research-portfolios/{portfolio_id}/shares",
    "/research-portfolios/{portfolio_id}/positions",
    "/research-portfolios/{portfolio_id}/positions/{ts_code}",
    "/research-portfolios/{portfolio_id}/compare", "/research-portfolios/{portfolio_id}/backtest",
    "/research-portfolios/{portfolio_id}/rebalance-draft",
    "/research-portfolios/{portfolio_id}/risk-budget",
    # batch · operations_routes (/reports, /scheduler, /notifications, /tasks)
    "/reports/premarket/generate/async", "/notifications/channels",
    "/notifications/logs", "/notifications/test", "/scheduler/status",
    "/scheduler/start", "/scheduler/stop", "/scheduler/runs",
    "/tasks", "/tasks/{task_id}", "/tasks/{task_id}/cancel",
    # batch · system_routes (/health, /meta, /admin ops/object/data-sync)
    "/health", "/meta", "/admin/ops/dashboard", "/admin/data-sync/strategy",
    "/admin/data-sync/coverage-snapshot", "/admin/data-sync/coverage-snapshot/async",
    "/admin/data-sync/catch-up-plan", "/admin/data-sync/catch-up/async",
    "/admin/news/governance-audit", "/admin/news/ingest-batches/{batch_id}/replay",
    "/admin/object-assets", "/admin/news-object-refs", "/admin/object-access-audits",
    # batch · config_routes / llm_routes / market(data-sources) / management(backup)
    "/config/llm/providers", "/config/llm/profiles", "/config/llm/profiles/{profile_id}",
    "/config/llm/profiles/{profile_id}/default", "/config/llm/profiles/{profile_id}/test",
    "/config/system/tushare", "/admin/config/system/tushare",
    "/admin/config/system/tushare/test", "/config/external-call-audits",
    "/llm/chat", "/llm/calls", "/admin/data-sources/health",
    "/admin/data-sources/health/run", "/admin/positions/repair-names",
    "/backup/list", "/backup/database", "/backup/export-table",
    # batch · theme/alert/decision/trade-journal/quant/iwencai/instruments/watchlist
    "/themes", "/themes/{theme_id}", "/themes/{theme_id}/members",
    "/themes/{theme_id}/members/{ts_code}", "/watchlist-groups",
    "/watchlist-groups/{group_id}", "/alert-rules", "/alert-rules/{rule_id}",
    "/alert-rules/{rule_id}/triggers", "/action-queue",
    "/action-queue/{action_id}/ack", "/action-queue/{action_id}/resolve",
    "/trade-plans", "/trade-plans/{plan_id}", "/trade-plans/{plan_id}/link-trade",
    "/decision-journal", "/trade-journal/analyze", "/quant/factors/bench",
    "/quant/backtest/runs", "/iwencai/query", "/iwencai/status",
    "/instruments/types", "/instruments", "/watchlist", "/watchlist/{ts_code}",
    # tail · account_workspace_routes cash-flows (HOLD released)
    "/investment-accounts/cash-flows", "/investment-accounts/{account_id}/cash-flows",
}


def test_phase3_bucket_b_routes_have_no_response_model() -> None:
    from src.main import app

    seen: set[str] = set()
    for route in iter_api_routes(app):
        path = getattr(route, "path", None)
        if path in _PHASE3_BUCKET_B:
            seen.add(path)
            assert getattr(route, "response_model", None) is None, path
    assert seen == _PHASE3_BUCKET_B


def test_phase3_bucket_b_documented_in_openapi() -> None:
    from src.main import app

    paths = app.openapi()["paths"]
    for p in _PHASE3_BUCKET_B:
        assert p in paths
