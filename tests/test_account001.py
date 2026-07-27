import hashlib
from pathlib import Path

import pytest


def _trade_fingerprint(row: dict[str, object]) -> str:
    parts = (
        row.get("account_id"),
        row.get("trade_date"),
        row.get("trade_time"),
        row.get("ts_code"),
        row.get("side"),
        row.get("price"),
        row.get("quantity"),
        row.get("external_id"),
    )
    return hashlib.sha256("|".join(str(part or "") for part in parts).encode("utf-8")).hexdigest()


def test_account001_revision_defines_workspace_tables_and_fields() -> None:
    source = Path("alembic/versions/20260607_005_account001_workspace.py").read_text(encoding="utf-8")
    drop_source = Path("alembic/versions/20260608_007_account001_drop_legacy_portfolio.py").read_text(encoding="utf-8")

    assert 'revision = "20260607_005"' in source
    assert 'down_revision = "20260607_004"' in source
    assert '"legacy_portfolio_id"' in source
    assert '"account_trade_reviews"' in source
    assert '"account_import_batches"' in source
    assert '"account_import_rows"' in source
    assert "uq_account_trades_fingerprint" in source
    assert 'revision = "20260608_007"' in drop_source
    assert 'down_revision = "20260607_006"' in drop_source
    assert 'op.drop_column("investment_accounts", "legacy_portfolio_id")' in drop_source


def test_trade_fingerprint_is_stable_and_changes_with_trade_identity() -> None:
    row = {
        "account_id": 1,
        "trade_date": "2026-06-05",
        "trade_time": "10:00:00",
        "ts_code": "000001.SZ",
        "side": "BUY",
        "price": "10.00",
        "quantity": "100",
        "external_id": "broker-1",
    }

    assert _trade_fingerprint(row) == _trade_fingerprint(dict(row))
    assert _trade_fingerprint(row) != _trade_fingerprint({**row, "quantity": "200"})


def test_account_workspace_routes_require_current_user_and_scope_services() -> None:
    route_source = Path("src/api/account_workspace_routes.py").read_text(encoding="utf-8")
    service_source = Path("src/services/account/account_workspace_service.py").read_text(encoding="utf-8")

    assert route_source.count("Depends(current_user)") >= 10
    assert "WHERE id = :account_id AND user_id = :user_id" in service_source
    assert "p.user_id = :user_id" in service_source
    assert "t.user_id = :user_id" in service_source
    assert "c.user_id = :user_id" in service_source


def test_legacy_account_and_investment_routes_are_removed_from_runtime() -> None:
    router_source = Path("src/api/router.py").read_text(encoding="utf-8")

    assert not Path("src/api/account_routes.py").exists()
    assert not Path("src/api/investment_routes.py").exists()
    assert "account_routes" not in router_source
    assert "investment_routes" not in router_source
    assert "account_router" not in router_source
    assert "investment_router" not in router_source


def test_task_and_report_routes_enforce_current_user_ownership() -> None:
    source = Path("src/api/operations_routes.py").read_text(encoding="utf-8")

    assert "created_by_user_id=user.id" in source
    assert "assert_account_owned(user.id, payload.account_id)" in source
    assert "list_user_reports(" in source
    assert "get_user_report(user.id, report_id)" in source
    assert "Depends(admin_user)" in source


def test_stock_analysis_routes_bind_reports_to_current_user_and_account() -> None:
    route_source = Path("src/api/stock_routes.py").read_text(encoding="utf-8")
    workflow_source = Path("src/workflows/stock_analysis_workflow.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/workflows/stock_analysis").glob("*.py")))
    handler_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")

    assert "user: CurrentUser = Depends(current_user)" in route_source
    assert "assert_account_owned(user.id, options.account_id)" in route_source
    assert "assert_account_owned(user.id, payload.account_id)" in route_source
    assert '"user_id": user.id' in route_source
    assert '"account_id": payload.account_id' in route_source
    assert "created_by_user_id=user.id" in route_source
    assert "account_id=payload.account_id" in route_source
    assert "account_id=options.account_id" in route_source
    assert "account_id: int | None = None" in schema_source
    assert "account_id=state.get(\"account_id\")" in workflow_source
    assert "account_id=payload.get(\"account_id\")" in handler_source


def test_recommendations_notifications_and_task_payloads_are_user_scoped() -> None:
    management_source = Path("src/api/management_routes.py").read_text(encoding="utf-8")
    operations_source = Path("src/api/operations_routes.py").read_text(encoding="utf-8")
    notification_source = Path("src/services/ops/notification_service.py").read_text(encoding="utf-8")
    recommendation_source = Path("src/services/ops/recommendation_service.py").read_text(encoding="utf-8")
    schema_source = Path("src/infrastructure/schema.py").read_text(encoding="utf-8")
    runtime_tables_source = Path("alembic/versions/20260609_021_db002h_runtime_pg_tables.py").read_text(encoding="utf-8")
    scheduler_source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")

    assert "user: CurrentUser = Depends(current_user)" in management_source
    assert "assert_account_owned(user.id, int(account_id))" in management_source
    assert "user_id=user.id" in management_source
    assert "account_id=account_id" in management_source
    assert "Depends(admin_user)" in management_source
    assert "account_id BIGINT" in schema_source
    assert "idx_system_recommendations_owner" in runtime_tables_source
    assert "user_id: int | None = None" in recommendation_source
    assert "account_id: int | None = None" in recommendation_source

    assert "_current_user_task_payload" in operations_source
    assert "scoped.pop(key, None)" in operations_source
    assert "scoped[\"user_id\"] = user.id" in operations_source
    assert "send_report_document(report=report" in operations_source
    assert "list_notification_logs(" in operations_source
    assert "user_id=user.id" in operations_source
    assert "account_id=account_id" in operations_source
    assert "account_id=payload.account_id" in operations_source
    assert "INSERT INTO notification_logs" in notification_source
    assert "family_id, user_id, account_id, report_id" in notification_source

    assert 'args={"skip_llm": False, "skip_notify": False}' in scheduler_source
    assert 'args={"limit_per_source": 30}' in scheduler_source
    assert 'args={}' in scheduler_source
    assert '"user_id": args.get("user_id", 1)' not in scheduler_source


def test_watchlist_routes_are_current_user_and_account_scoped() -> None:
    route_source = Path("src/api/stock_routes.py").read_text(encoding="utf-8")
    service_source = Path("src/services/ops/watchlist_service.py").read_text(encoding="utf-8")
    schema_source = Path("src/infrastructure/schema.py").read_text(encoding="utf-8")
    watchlist_migration_source = Path("alembic/versions/20260609_023_watchlist_postgres.py").read_text(encoding="utf-8")

    assert "def list_watchlist_api(" in route_source
    assert "user: CurrentUser = Depends(current_user)" in route_source
    assert "assert_account_owned(user.id, account_id)" in route_source
    assert "assert_account_owned(user.id, payload.account_id)" in route_source
    assert "user_id=user.id" in route_source
    assert "account_id=payload.account_id" in route_source
    assert "remove_watchlist_item(ts_code, user_id=user.id, account_id=account_id)" in route_source

    assert "account_id BIGINT" in schema_source
    assert '"watchlist"' in watchlist_migration_source
    assert "idx_watchlist_owner" in watchlist_migration_source
    assert "uq_watchlist_owner_code" in watchlist_migration_source
    assert "FROM portfolios AS p" not in watchlist_migration_source
    assert "COALESCE(user_id, -1) = COALESCE(:user_id, -1)" in service_source
    assert "COALESCE(account_id, -1) = COALESCE(:account_id, -1)" in service_source
    assert "fetch_one" in service_source
    assert "fetch_all" in service_source
    assert "execute" in service_source
    assert "from src.infrastructure.database" not in service_source
    assert "legacy portfolio_id watchlist scope is retired; use account_id" in service_source
    assert "portfolio_id = COALESCE(?, portfolio_id)" not in service_source


def test_portfolio_analytics_routes_prefer_current_user_account_scope() -> None:
    route_source = Path("src/api/analytics_routes.py").read_text(encoding="utf-8")
    service_source = Path("src/services/account/account_workspace_service.py").read_text(encoding="utf-8")
    readiness_source = Path("src/services/report/report_readiness_service.py").read_text(encoding="utf-8")

    assert route_source.count("user: CurrentUser = Depends(current_user)") >= 6
    assert "_account_scoped_overview" in route_source
    assert "account_workspace_service.account_analysis_overview" in route_source
    assert "account_workspace_service.list_positions(user.id, account_id" in route_source
    assert "_reject_legacy_portfolio(portfolio_id=portfolio_id)" in route_source
    assert "legacy Family/Portfolio analytics scope is retired; use account_id" in route_source
    assert "scan_report_readiness_targets(" in route_source
    assert "account_id=account_id" in route_source
    # DM-3 Phase 2b: trade-reviews/stats route + its _account_trade_review_stats helper pruned (Part A 删候选);
    # the helper was the sole carrier of list_reviews(user.id, account_id), so both that assert and the helper assert retire.

    assert "account_workspace_service.list_position_ts_codes(int(user_id), account_id)" in readiness_source
    assert "list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id)" in readiness_source
    assert "list_holding_ts_codes" not in readiness_source
    assert "t.confidence_score, t.emotion_score" in service_source


@pytest.mark.slow
def test_remaining_frontend_private_entrypoints_use_account_scope() -> None:
    news_route_source = Path("src/api/news_event_routes.py").read_text(encoding="utf-8")
    market_route_source = Path("src/api/market_routes.py").read_text(encoding="utf-8")
    quote_route_source = Path("src/api/quote_routes.py").read_text(encoding="utf-8")
    management_route_source = Path("src/api/management_routes.py").read_text(encoding="utf-8")
    scheduler_source = Path("src/schedulers/jobs.py").read_text(encoding="utf-8")
    market_data_source = Path("src/services/market/market_data_service.py").read_text(encoding="utf-8")
    news_service_source = Path("src/services/news_service.py").read_text(encoding="utf-8")
    task_source = Path("src/services/data_sync/task_handlers.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/task_handler_parts").glob("*.py")))
    premarket_source = Path("src/workflows/premarket_workflow.py").read_text(encoding="utf-8")
    event_workflow_source = Path("src/workflows/event_driven_news_workflow.py").read_text(encoding="utf-8")
    signal_event_source = Path("src/services/event/signal_event_service.py").read_text(encoding="utf-8")
    historical_source = Path("src/services/ops/historical_research_service.py").read_text(encoding="utf-8")
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")
    research_hook_source = Path("web/src/api/researchHooks.ts").read_text(encoding="utf-8")
    account_workspace_hook_source = Path("web/src/api/accountWorkspaceHooks.ts").read_text(encoding="utf-8")
    operations_hook_source = Path("web/src/api/operationsHooks.ts").read_text(encoding="utf-8")
    app_source = Path("web/src/App.tsx").read_text(encoding="utf-8")
    account_page_source = Path("web/src/pages/InvestmentAccountsPage.tsx").read_text(encoding="utf-8")

    assert "def sync_news_api(payload: NewsSyncRequest, user: CurrentUser = Depends(current_user))" in news_route_source
    assert "payload.account_id" in news_route_source
    assert "_reject_legacy_scope(family_id=payload.family_id, portfolio_id=payload.portfolio_id)" in news_route_source
    assert "account_workspace_service.list_position_ts_codes(user.id, payload.account_id)" in news_route_source
    assert "list_watchlist_ts_codes(user_id=user.id, account_id=payload.account_id)" in news_route_source
    assert "account_id=payload.account_id" in news_route_source
    assert "def list_holding_related_news_api(" in news_route_source
    assert "account_id: int | None = Query(default=None)" in news_route_source
    assert "_reject_legacy_scope(portfolio_id=portfolio_id)" in news_route_source
    assert "def event_driven_report_api(" in news_route_source
    assert "user: CurrentUser = Depends(current_user)" in news_route_source
    assert "_reject_legacy_scope(family_id=options.family_id, portfolio_id=options.portfolio_id)" in news_route_source
    assert "account_workspace_service.assert_account_owned(user.id, options.account_id)" in news_route_source
    assert '"account_id": options.account_id' in news_route_source
    assert "created_by_user_id=user.id" in news_route_source
    assert "legacy Family/Portfolio event scope is retired; use account_id" in news_route_source
    assert "def sync_market_signal_events_api(" in news_route_source
    assert "account_id: int | None = Query(default=None)" in news_route_source
    assert "account_workspace_service.assert_account_owned(user.id, account_id)" in news_route_source
    assert "def backfill_historical_market_signals_async_api(" in news_route_source
    assert '"account_id": payload.account_id' in news_route_source

    assert 'detail="use /market/holdings/sync/account"' in market_route_source
    assert 'detail="use /market/holdings/sync/account/async"' in market_route_source
    assert "account_workspace_service.list_position_ts_codes(user.id, payload.account_id)" in market_route_source
    assert "legacy portfolio_id holdings scope is retired; use account_id" in market_route_source
    assert "list_holding_ts_codes(portfolio_id=portfolio_id)" not in market_route_source
    assert '"user_id": user.id' in market_route_source
    assert "created_by_user_id=user.id" in market_route_source
    assert '"ts_codes": ts_codes' in market_route_source
    assert "legacy Portfolio holding market sync is retired; use account_id with explicit ts_codes" in market_data_source
    assert "list_holding_ts_codes" not in market_data_source
    assert "account_id=account_id" in task_source
    assert "int(account_id) if account_id is not None else None" in task_source
    assert "legacy portfolio_id holding market task scope is retired; use account_id" in task_source
    assert "list_holding_ts_codes" not in task_source

    assert "account_id: int | None = None" in premarket_source
    assert "account_workspace_service.list_positions(int(user_id), int(account_id), realtime=True)" in premarket_source
    assert "account_workspace_service.list_positions(int(user_id), None, realtime=True)" in premarket_source
    assert "account_id=state.get(\"account_id\")" in premarket_source
    assert "account_id=payload.get(\"account_id\")" in task_source

    assert "account_id: int | None = None" in event_workflow_source
    assert "account_id=account_id" in event_workflow_source
    assert "account_id=account_id" in news_service_source
    assert "legacy portfolio_id news scope is retired; use account_id" in news_service_source
    assert "list_holding_ts_codes" not in news_service_source
    assert "account_id=payload.get(\"account_id\")" in task_source
    assert "account_workspace_service.list_position_ts_codes(int(user_id), account_id)" in signal_event_source
    assert "list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id)" in signal_event_source
    assert "list_holding_ts_codes" not in signal_event_source
    assert "account_id: int | None = None" in historical_source
    assert "account_workspace_service.list_position_ts_codes(int(user_id), account_id)" in historical_source
    assert "list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id)" in historical_source
    assert "list_holding_ts_codes" not in historical_source
    assert "account_id: int | None = None" in schema_source[schema_source.index("class EventMarketSignalBackfillRequest"):]

    assert "def fund_flow_holdings_api(" in quote_route_source
    assert "account_id: int | None = Query(default=None)" in quote_route_source
    assert "account_workspace_service.list_position_ts_codes(user.id, account_id)" in quote_route_source
    assert "legacy portfolio_id holdings scope is retired; use account_id" in quote_route_source
    assert "list_holding_ts_codes" not in quote_route_source

    assert "legacy cash-flow API is retired; use /investment-accounts" in management_route_source
    assert "CashFlowCreate" not in management_route_source
    assert "from src.services.cash_flow_service" not in management_route_source
    assert "class CashFlowCreate" not in schema_source

    assert "from src.services.account import account_workspace_service" in scheduler_source
    assert "list_holding_ts_codes" not in scheduler_source
    assert '"portfolio_id": None' in scheduler_source
    assert '"family_id": None' in scheduler_source
    assert "account_workspace_service.list_position_ts_codes(int(user_id), account_id)" in scheduler_source

    assert "useHoldingNews(accountId" in research_hook_source
    assert "account_id: accountId || undefined" in research_hook_source
    assert "useHoldingsFundFlow(accountId" in research_hook_source
    assert "portfolio_id: portfolioId" not in research_hook_source[: research_hook_source.index("export function useRunEventDrivenWorkflow")]

    assert not Path("web/src/api/accountHooks.ts").exists()
    assert '"/investment-accounts/positions"' in account_workspace_hook_source
    assert '"/investment-accounts/trades"' in account_workspace_hook_source
    assert '"/investment-accounts/reviews"' in account_workspace_hook_source
    assert '"/investment-accounts/recalculate"' in account_workspace_hook_source
    assert "{ account_id: accountId }" in account_workspace_hook_source

    assert '"/investment-accounts/cash-flows"' in operations_hook_source
    assert '"/cash-flows"' not in operations_hook_source
    assert "useAccountCashFlows(accountId)" in account_page_source
    assert "useCreateAccountCashFlow()" in account_page_source
    assert "family_id:" not in account_page_source
    assert "portfolio_id:" not in account_page_source
    for retired_page in ("PortfolioPage", "TradesPage", "ReviewsPage", "CashFlowsPage"):
        assert retired_page not in app_source


def test_account_trade_import_uses_account_workspace_tables_and_routes() -> None:
    route_source = Path("src/api/account_workspace_routes.py").read_text(encoding="utf-8")
    import_source = Path("src/services/account/account_trade_import_service.py").read_text(encoding="utf-8")
    schema_source = Path("src/domain/schemas.py").read_text(encoding="utf-8")
    main_source = Path("src/main.py").read_text(encoding="utf-8")

    assert not Path("src/services/trade_import_service.py").exists()
    # K-37 revives the five canonical account import endpoints.
    assert '"/{account_id}/imports"' in route_source
    assert '"/imports"' in route_source
    assert '"/imports/{batch_id}/rows"' in route_source
    assert '"/imports/{batch_id}/confirm"' in route_source
    assert '"/imports/{batch_id}/revert"' in route_source
    assert "user: CurrentUser = Depends(current_user)" in route_source  # live account handlers remain

    assert "SUPPORTED_TEMPLATES" in import_source
    assert '"CITIC"' in import_source
    assert '"GUOTAI_HAITONG"' in import_source
    assert '"HUATAI"' in import_source
    assert "account_import_batches" in import_source
    assert "account_import_rows" in import_source
    assert "owned_account_in_session(" in import_source
    assert "trade_fingerprint = ANY(CAST(:fingerprints AS varchar[]))" in import_source
    assert "insert_account_trades_bulk(" in import_source
    assert "recalculate_account_in_session(" in import_source
    assert "import_batch_id" in import_source
    assert "status = 'REVERTED'" in import_source
    assert "jsonb_to_recordset(CAST(:rows AS jsonb))" in import_source
    assert "normalized_data jsonb" in import_source
    assert "portfolio_id" not in import_source
    assert "TradeReviewWorkflowRequest" not in schema_source
    assert "文件/OCR/API 同步入口" not in main_source
    assert "账户交易流水、CSV/XLSX 导入和复盘统计" in main_source

def test_unknown_industry_does_not_trigger_false_overload() -> None:
    from src.services.portfolio.portfolio_risk_service import _industry_message, _risk_flags

    rows = [{"industry": "UNKNOWN", "weight": 1.0}]
    flags = _risk_flags(
        industry_exposure=rows,
        factor_exposure=[],
        factor_details=[],
        concentration={},
        factor_budget={},
        stress_tests={},
    )

    assert not any(flag.get("type") == "industry" for flag in flags)
    assert "行业元数据" in _industry_message([], unknown_weight=1.0)
